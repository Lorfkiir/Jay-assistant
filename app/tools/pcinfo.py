"""«Мой компьютер»: загрузка сейчас, характеристики, советы и статистика пользования. Только чтение, ничего не меняет."""
import logging
import shutil
import subprocess
import threading
import time

from core.util import IS_WINDOWS

log = logging.getLogger("pc")

TOOL_RU = {"open_app": "запуск программ", "close_app": "закрытие программ", "set_volume": "громкость", "mute": "звук", "media_key": "музыка и пауза",
           "web_search": "поиск", "search_internet": "поиск фактов", "open_website": "сайты", "get_weather": "погода", "get_news": "новости",
           "set_timer": "таймеры", "set_reminder": "напоминания", "run_scenario": "режимы", "browser_tabs": "вкладки", "power": "питание",
           "arrange_windows": "раскладка окон", "screen": "экран и яркость", "files_find": "поиск файлов", "open_file": "открытие файлов",
           "show_desktop": "рабочий стол", "play_music": "музыка", "notifications": "уведомления", "health_check": "проверка ПК",
           "radio": "Wi-Fi и Bluetooth", "window_control": "окна", "press_keys": "клавиши", "get_rates": "курсы", "calculate": "счёт"}


GPU_PS = ("while($true){try{$s=(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -ErrorAction Stop).CounterSamples|"
          "Measure-Object CookedValue -Sum;[int][math]::Min(100,[math]::Round($s.Sum))}catch{'x'};Start-Sleep -Seconds 2}")


class GpuMeter:
    """Загрузка видеокарты: один фоновый PowerShell читает счётчик Windows раз в пару секунд, пока открыто окно «Мой компьютер»
    (touch вызывается при каждом опросе); через 20 секунд тишины процесс останавливается и ничего не нагружает."""
    IDLE = 20

    def __init__(self, spawn=None, clock=time.monotonic):
        self.spawn = spawn or self._spawn
        self.clock = clock
        self.value, self._touched, self._proc, self._lock = None, 0.0, None, threading.Lock()

    @staticmethod
    def _spawn():
        flags = 0x08000000 if IS_WINDOWS else 0                  # CREATE_NO_WINDOW
        return subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", GPU_PS], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, creationflags=flags)

    def touch(self):
        with self._lock:
            self._touched = self.clock()
            if self._proc is not None:
                return self.value
            try:
                self._proc = self.spawn()
            except OSError:
                return None
        threading.Thread(target=self._read, args=(self._proc,), daemon=True, name="gpu-meter").start()
        return self.value

    def _read(self, proc):
        try:
            for line in proc.stdout:
                line = line.strip()
                self.value = int(line) if line.isdigit() else None
                if self.clock() - self._touched > self.IDLE:
                    break
        except (OSError, ValueError):
            pass
        finally:
            self.stop(proc)

    def stop(self, proc=None):
        with self._lock:
            if proc is not None and proc is not self._proc:
                return
            p, self._proc, self.value = self._proc, None, None
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass


def fmt_minutes(m):
    m = int(round(m))
    if m < 60:
        return f"{m} мин"
    h, r = divmod(m, 60)
    return f"{h} ч {r} мин" if r else f"{h} ч"


class PC:
    def __init__(self, device, stats, memory=None, backend=None, disk=None, clock=time.time, gpu=None):
        self.device, self.stats, self.memory, self.clock = device, stats, memory, clock
        self.gpu = gpu if gpu is not None else (GpuMeter() if IS_WINDOWS else None)
        if backend is None:
            from . import win as backend
        self.b = backend
        self.disk = disk or (lambda: shutil.disk_usage("C:\\" if IS_WINDOWS else "/"))
        self._cpu = None

    # ---------- сейчас ----------
    def cpu_percent(self):
        try:
            idle, kern, user = self.b.cpu_times()
        except Exception:
            return None
        prev, self._cpu = self._cpu, (idle, kern, user)
        if not prev:
            return None
        di, dk, du = idle - prev[0], kern - prev[1], user - prev[2]
        total = dk + du                                     # ядро уже включает простой
        return max(0, min(100, round(100 * (total - di) / total))) if total > 0 else None

    def live(self):
        out = {"cpu": self.cpu_percent(), "gpu": self.gpu.touch() if self.gpu else None}
        try:
            load, total, free = self.b.memory_status()
            out.update(ram=load, ram_total=round(total, 1), ram_free=round(free, 1))
        except Exception:
            out.update(ram=None)
        try:
            t, used, free = self.disk()
            out.update(disk=round(100 * used / t) if t else None, disk_free=round(free / 2**30), disk_total=round(t / 2**30))
        except OSError:
            out.update(disk=None)
        try:
            pct, plugged = self.b.battery()
            out.update(battery=pct, plugged=bool(plugged))
        except Exception:
            out.update(battery=None)
        try:
            out["uptime_h"] = round(self.b.uptime_seconds() / 3600, 1)
        except Exception:
            out["uptime_h"] = None
        return out

    # ---------- характеристики ----------
    def specs(self):
        p = self.device.profile() if self.device else {}
        rows = []
        for label, key in (("Модель", "model"), ("Система", "os"), ("Процессор", "cpu")):
            if p.get(key):
                rows.append((label, str(p[key])))
        if p.get("cores"):
            rows.append(("Потоков процессора", str(p["cores"])))
        if p.get("ram_gb"):
            rows.append(("Память", f"{p['ram_gb']} ГБ"))
        if p.get("gpu"):
            rows.append(("Видеокарта", ", ".join(map(str, p["gpu"]))))
        if p.get("screens"):
            rows.append(("Экраны", ", ".join(map(str, p["screens"]))))
        for d in p.get("disks", []) or []:
            rows.append(("Диск", str(d)))
        rows.append(("Тип", "ноутбук" if p.get("laptop") else "настольный компьютер") if p else ("Тип", "пока определяется"))
        return rows

    def names(self):
        """Названия железа для плиток: процессор, видеокарта, память, диск."""
        p = self.device.profile() if self.device else {}
        gpus = p.get("gpu") or []
        disks = p.get("disks") or []
        return {"cpu": str(p.get("cpu") or ""), "gpu": str(gpus[0]) if gpus else "",
                "ram": f"{p['ram_gb']} ГБ" if p.get("ram_gb") else "", "disk": next((str(d).split(", свободно")[0] for d in disks if str(d).upper().startswith("C:")), str(disks[0]).split(", свободно")[0] if disks else ""),
                "battery": ""}

    # ---------- советы ----------
    def advice(self, live=None):
        live = live or self.live()
        tips = []
        if live.get("disk") is not None:
            if live["disk"] >= 92:
                tips.append(f"Диск C почти заполнен, свободно {live['disk_free']} ГБ. Скажи «очисти компьютер», я покажу, что можно удалить, и ничего не удалю без твоего «да».")
            elif live["disk"] >= 85:
                tips.append(f"На диске C осталось {live['disk_free']} ГБ. Скоро стоит почистить: «Джей, очистка».")
        if live.get("ram") is not None:
            if live["ram"] >= 88:
                tips.append(f"Память занята на {live['ram']}%. Спроси «что нагружает компьютер» и закрой лишнее, например вкладки браузера.")
            elif live["ram"] >= 75 and (live.get("ram_total") or 99) <= 8.5:
                tips.append(f"Памяти всего {live['ram_total']:.0f} ГБ и она занята на {live['ram']}%: меньше открытых вкладок и программ в фоне ускорит работу.")
        if live.get("cpu") is not None and live["cpu"] >= 90:
            tips.append("Процессор загружен почти полностью. Скажи «почему тормозит», я найду, что его грузит.")
        if live.get("uptime_h") and live["uptime_h"] >= 24 * 7:
            tips.append(f"Компьютер не перезагружался {live['uptime_h'] / 24:.0f} дн. Перезагрузка освободит память и применит обновления.")
        if live.get("battery") is not None and not live.get("plugged") and live["battery"] <= 20:
            tips.append(f"Заряд {live['battery']}%. Скажи «режим экономии энергии» и подключи зарядку.")
        top = self.stats.report("week")["apps"] if self.stats else []
        if top and top[0][1] >= 600 and top[0][0] in ("Chrome", "Edge", "Firefox", "Яндекс Браузер", "Opera", "Brave"):
            tips.append(f"Больше всего времени ты проводишь в браузере ({fmt_minutes(top[0][1])} за неделю). Лишние вкладки съедают память: «закрой остальные вкладки».")
        if not tips:
            tips.append("Всё в порядке: диск, память и процессор в норме.")
        return tips

    # ---------- всё для окна ----------
    def data(self, period="week"):
        live = self.live()
        stats = self.stats.report(period) if self.stats else {}
        used = []
        if self.memory:
            used = [(n, c) for n, c in self.memory.top(8)]
        for key in ("tools",):
            stats[key] = [(TOOL_RU.get(n, n), c) for n, c in stats.get(key, [])]
        return {"live": live, "specs": self.specs(), "advice": self.advice(live), "stats": stats, "launches": used, "names": self.names()}

    # ---------- словами (для голоса и нейросети) ----------
    def report(self, part="all"):
        live = self.live()
        out = []
        part = str(part or "all").lower()
        if part in ("all", "load"):
            bits = []
            if live.get("cpu") is not None:
                bits.append(f"процессор {live['cpu']}%")
            if live.get("ram") is not None:
                bits.append(f"память {live['ram']}% из {live['ram_total']:.0f} ГБ")
            if live.get("disk") is not None:
                bits.append(f"диск C занят на {live['disk']}%, свободно {live['disk_free']} ГБ")
            if live.get("battery") is not None:
                bits.append(f"батарея {live['battery']}%" + (", на зарядке" if live.get("plugged") else ""))
            if live.get("uptime_h") is not None:
                bits.append(f"включён {live['uptime_h']:.0f} ч")
            if bits:
                out.append("Сейчас: " + ", ".join(bits) + ".")
        if part in ("all", "specs"):
            specs = self.specs()
            if specs:
                out.append("Характеристики: " + "; ".join(f"{k}: {v}" for k, v in specs) + ".")
        if part in ("all", "stats") and self.stats:
            r = self.stats.report("week")
            if r["active_min"]:
                apps = ", ".join(f"{n} {fmt_minutes(m)}" for n, m in r["apps"][:5])
                out.append(f"За неделю за компьютером {fmt_minutes(r['active_min'])}" + (f", чаще всего: {apps}." if apps else "."))
            else:
                out.append("Статистики пока нет: она копится, пока включена в настройках.")
        if part in ("all", "advice"):
            out.append("Советы: " + " ".join(self.advice(live)))
        return " ".join(out) or "Данных пока нет."
