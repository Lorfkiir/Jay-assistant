"""Умный дом: устройства Xiaomi (пылесос, розетки, лампы) по локальной сети. Список хранится в хранилище ключей."""
import ipaddress
import json
import logging

from .miio import Device, MiioError, MiioTimeout
from .text import fold

log = logging.getLogger("home")

KINDS = {"vacuum": "Робот-пылесос Roborock", "vacuum_miot": "Робот-пылесос Xiaomi / Dreame", "switch": "Розетка или лампа"}
KIND_WORDS = {"vacuum": ("пылесос", "робот", "уборщик"), "vacuum_miot": ("пылесос", "робот", "уборщик"), "switch": ("розетк", "ламп", "свет", "торшер")}
MIOT_STATES = {1: "убирает", 2: "ждёт", 3: "на паузе", 4: "ошибка", 5: "едет на станцию", 6: "заряжается", 7: "собирает пыль", 8: "моет", 9: "сушит"}
# MIoT-пылесосы (Xiaomi, Dreame): действия siid/aiid
MIOT_ACTIONS = {"start": (2, 1), "stop": (2, 2), "pause": (2, 2), "home": (3, 1), "find": (7, 1)}
VACUUM_STATES = {1: "запускается", 2: "не на станции", 3: "ждёт", 5: "убирает", 6: "возвращается на станцию", 7: "на пульте", 8: "заряжается",
                 9: "проблема с зарядкой", 10: "на паузе", 11: "точечная уборка", 12: "ошибка", 14: "обновляется", 15: "едет к станции",
                 16: "едет в точку", 17: "уборка зоны", 18: "уборка комнаты"}
FAN = {"тихо": 101, "обычно": 102, "сильно": 103, "максимум": 104}
ACTIONS = {"vacuum": {"start": "app_start", "stop": "app_stop", "pause": "app_pause", "home": "app_charge", "find": "find_me"}}


class Home:
    def __init__(self, keys, device_factory=Device):
        self.keys, self.factory = keys, device_factory

    def devices(self) -> list:
        try:
            raw = json.loads(self.keys.get("home_devices") or "[]")
            return [d for d in raw if isinstance(d, dict) and d.get("name") and d.get("ip") and d.get("token")]
        except ValueError:
            return []

    def public(self) -> list:
        return [{"name": d["name"], "ip": d["ip"], "kind": d.get("kind", "vacuum")} for d in self.devices()]

    def _save(self, items):
        self.keys.set("home_devices", json.dumps(items, ensure_ascii=False))

    def add(self, name, ip, token, kind) -> str:
        name, ip, token = str(name or "").strip(), str(ip or "").strip(), str(token or "").strip().lower()
        if kind not in KINDS:
            return "Выбери тип устройства."
        if not name or len(name) > 40:
            return "Дай устройству короткое имя."
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            return "Адрес устройства: четыре числа через точку, например 192.168.1.50."
        try:
            Device(ip, token)
        except MiioError as e:
            return str(e).capitalize() + "."
        items = [d for d in self.devices() if fold(d["name"]) != fold(name)]
        items.append({"name": name, "ip": ip, "token": token, "kind": kind})
        self._save(items)
        return ""

    def remove(self, name):
        self._save([d for d in self.devices() if d["name"] != name])

    def find(self, query: str = ""):
        """Устройство по названию или по роду («пылесос»); единственное устройство подходит и без названия."""
        items = self.devices()
        q = fold(query or "")
        if not q:
            return items[0] if len(items) == 1 else None
        for d in items:                                                     # точное название
            if fold(d["name"]) == q:
                return d
        named = [d for d in items if q in fold(d["name"]) or fold(d["name"]) in q]
        if named:
            return max(named, key=lambda d: len(fold(d["name"]))) if len({len(fold(d["name"])) for d in named}) == len(named) else None
        kind = [d for d in items if any(w in q for w in KIND_WORDS.get(d.get("kind"), ()))]
        return kind[0] if len(kind) == 1 else None                          # несколько подходящих: пусть уточнят, чем выключать не то

    def run(self, device: str = "", action: str = "status", level: str = "") -> str:
        items = self.devices()
        if not items:
            return "Устройства не добавлены: вкладка «Умный дом» в настройках."
        d = self.find(device)
        if d is None:
            return "Уточни устройство. Есть: " + ", ".join(i["name"] for i in items) + "."
        try:
            dev = self.factory(d["ip"], d["token"])
            return self._act(dev, d, str(action or "status").lower(), str(level or "").lower())
        except MiioError as e:
            return f"«{d['name']}»: {e}."
        except ImportError:
            return "Не хватает компонента для шифрования (cryptography). Переустанови Джея."
        except OSError as e:
            return f"«{d['name']}»: нет связи ({str(e)[:80]})."

    @staticmethod
    def _switch_state(dev) -> str:
        try:
            res = dev.call("get_properties", [{"did": "jay", "siid": 2, "piid": 1}])
            if isinstance(res, list) and res and isinstance(res[0], dict) and res[0].get("code", 0) == 0 and "value" in res[0]:
                return "включена" if res[0]["value"] else "выключена"
        except MiioTimeout:
            raise
        except MiioError:
            pass
        try:                                                            # старые розетки и лампы
            res = dev.call("get_prop", ["power"])
            if isinstance(res, list) and res:
                return "включена" if str(res[0]).lower() in ("on", "true", "1") else "выключена"
        except MiioTimeout:
            raise
        except MiioError:
            pass
        return "в неизвестном состоянии: устройство не отдаёт его"

    @staticmethod
    def _switch(dev, on: bool):
        """Новые устройства понимают MIoT (set_properties), старые розетки и лампы только set_power / set_on."""
        error = None
        try:
            res = dev.call("set_properties", [{"did": "jay", "siid": 2, "piid": 1, "value": on}])
            if not (isinstance(res, list) and res and isinstance(res[0], dict) and res[0].get("code", 0) != 0):
                return
        except MiioTimeout:
            raise
        except MiioError as e:
            error = e
        for method, params in (("set_power", ["on" if on else "off"]), ("set_on" if on else "set_off", [])):
            try:
                dev.call(method, params)
                return
            except MiioTimeout:
                raise
            except MiioError as e:
                error = e
        raise error or MiioError("устройство не поддерживает включение")

    @staticmethod
    def _miot_vacuum(dev, name, action) -> str:
        if action in MIOT_ACTIONS:
            siid, aiid = MIOT_ACTIONS[action]
            res = dev.call("action", {"did": f"call-{siid}-{aiid}", "siid": siid, "aiid": aiid, "in": []})
            if isinstance(res, dict) and res.get("code", 0) != 0:
                raise MiioError(f"пылесос не принял команду (код {res.get('code')})")
            return {"start": "Поехал убирать.", "stop": "Остановил уборку.", "pause": "Поставил на паузу.", "home": "Еду на станцию.",
                    "find": "Подаю сигнал."}[action]
        if action == "status":
            res = dev.call("get_properties", [{"did": "st", "siid": 2, "piid": 1}, {"did": "bt", "siid": 3, "piid": 1}])
            vals = {r.get("did"): r.get("value") for r in (res if isinstance(res, list) else []) if isinstance(r, dict) and r.get("code", 0) == 0}
            return f"«{name}»: {MIOT_STATES.get(vals.get('st'), 'состояние неизвестно')}, заряд {vals.get('bt', '?')}%."
        return "Для этого пылесоса есть: start, stop, pause, home, find, status."

    def _act(self, dev, d, action, level) -> str:
        name = d["name"]
        if d.get("kind") == "switch":
            if action in ("on", "off"):
                self._switch(dev, action == "on")
                return f"«{name}» {'включена' if action == 'on' else 'выключена'}."
            if action == "status":
                return f"«{name}» {self._switch_state(dev)}."
            return "Для розетки и лампы есть on и off."
        if d.get("kind") == "vacuum_miot":
            return self._miot_vacuum(dev, name, action)
        if action in ACTIONS["vacuum"]:
            dev.call(ACTIONS["vacuum"][action])
            return {"start": "Поехал убирать.", "stop": "Остановил уборку.", "pause": "Поставил на паузу.", "home": "Еду на станцию.",
                    "find": "Подаю сигнал."}[action]
        if action == "fan":
            if level not in FAN:
                return "Мощность: " + ", ".join(FAN) + "."
            dev.call("set_custom_mode", [FAN[level]])
            return f"Мощность: {level}."
        if action == "status":
            st = (dev.call("get_status") or [{}])[0]
            state = VACUUM_STATES.get(st.get("state"), "состояние неизвестно")
            text = f"«{name}»: {state}, заряд {st.get('battery', '?')}%"
            if st.get("error_code"):
                text += f", код ошибки {st['error_code']}"
            return text + "."
        return "Для пылесоса есть: start, stop, pause, home, find, fan, status."
