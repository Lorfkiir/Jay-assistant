"""Знание о самом компьютере и удобные настройки Windows: профиль устройства, .
Всё, что меняет систему, обратимо и не требует прав администратора. Профиль собирается один раз в фоне и лежит в data/device.json."""
import json
import logging
import os
import shutil
import time
from pathlib import Path

from core import paths
from core.util import IS_WINDOWS, powershell, read_json, write_json

log = logging.getLogger("device")

PROFILE_PS = r"""
$o = [ordered]@{}
$cs = Get-CimInstance Win32_ComputerSystem; $os = Get-CimInstance Win32_OperatingSystem
$o.model = "$($cs.Manufacturer) $($cs.Model)"
$o.os = "$($os.Caption) $($os.Version)"
$o.cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$o.cores = (Get-CimInstance Win32_Processor | Measure-Object NumberOfLogicalProcessors -Sum).Sum
$o.ram_gb = [math]::Round($cs.TotalPhysicalMemory / 1GB)
$o.gpu = @(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name })
$o.screens = @(Get-CimInstance Win32_VideoController | Where-Object { $_.CurrentHorizontalResolution } | ForEach-Object { "$($_.CurrentHorizontalResolution)x$($_.CurrentVerticalResolution)" })
$o.disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { "$($_.DeviceID) $([math]::Round($_.Size/1GB)) ГБ, свободно $([math]::Round($_.FreeSpace/1GB))" })
$o.laptop = [bool](Get-CimInstance Win32_Battery)
$o.language = (Get-Culture).Name
$o.browser = try { (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice').ProgId } catch { '' }
$o | ConvertTo-Json -Compress
"""

STARTUP_PS = r"""
Get-CimInstance Win32_StartupCommand | ForEach-Object { "$($_.Name)|$($_.Location)" }
"""



def profile_line(profile):
    """Короткая строка для подсказки нейросети: что за компьютер у человека."""
    if not isinstance(profile, dict) or not profile:
        return ""
    bits = []
    if profile.get("model"):
        bits.append(str(profile["model"]).strip())
    if profile.get("os"):
        bits.append(str(profile["os"]).strip())
    if profile.get("cpu"):
        bits.append(f"{str(profile['cpu']).strip()} ({profile.get('cores', '?')} потоков)")
    if profile.get("ram_gb"):
        bits.append(f"{profile['ram_gb']} ГБ памяти")
    gpu = profile.get("gpu")
    if gpu:
        bits.append("видео: " + ", ".join(gpu if isinstance(gpu, list) else [gpu]))
    bits.append("ноутбук" if profile.get("laptop") else "стационарный ПК")
    screens = profile.get("screens")
    if screens:
        bits.append("экраны: " + ", ".join(screens if isinstance(screens, list) else [screens]))
    return "; ".join(bits)


class Device:
    def __init__(self, ps=powershell, file=None, sleep=time.sleep):
        self.ps = ps
        self.file = Path(file or (paths.DATA / "device.json"))
        self._profile = None

    def profile(self):
        if self._profile is None:
            self._profile = read_json(self.file, {}).get("profile", {})
        return self._profile

    def refresh(self, force=False):
        """Собрать профиль, если его нет или он старше недели. Работает в фоне и никогда не бросает исключений."""
        if not IS_WINDOWS:
            return {}
        try:
            saved = read_json(self.file, {})
            if not force and saved.get("profile") and time.time() - saved.get("time", 0) < 7 * 86400:
                self._profile = saved["profile"]
                return self._profile
            code, out = self.ps(PROFILE_PS, timeout=40, low=True)
            data = json.loads(out[out.index("{"):out.rindex("}") + 1])
            write_json(self.file, {"time": time.time(), "profile": data})
            self._profile = data
            return data
        except Exception:
            log.exception("профиль устройства")
            return self._profile or {}

    def line(self):
        return profile_line(self.profile())

    # ---------- инструменты ----------
    def about(self, refresh=False):
        data = self.refresh(True) if refresh else (self.profile() or self.refresh())
        if not data:
            return "Профиль компьютера пока не собран. Попробуй через минуту."
        parts = [profile_line(data)]
        if data.get("disks"):
            parts.append("диски: " + "; ".join(data["disks"]))
        if data.get("browser"):
            parts.append("браузер по умолчанию: " + str(data["browser"]))
        return ". ".join(parts) + "."

    def startup_apps(self):
        if not IS_WINDOWS:
            return "Доступно только в Windows."
        code, out = self.ps(STARTUP_PS, timeout=20)
        rows = [r.split("|")[0].strip() for r in out.splitlines() if "|" in r]
        if not rows:
            return "В автозагрузке ничего не нашёл."
        return f"В автозагрузке {len(rows)}: " + ", ".join(rows[:25]) + ". Отключить можно в Диспетчере задач, вкладка «Автозагрузка»: открыть его?"

    def disks(self):
        out = []
        roots = [f"{c}:\\" for c in "CDEFGH" if os.path.exists(f"{c}:\\")] if IS_WINDOWS else ["/"]
        for r in roots:
            try:
                total, used, free = shutil.disk_usage(r)
                out.append(f"{r[:2]} свободно {free / 2**30:.0f} из {total / 2**30:.0f} ГБ")
            except OSError:
                continue
        return "; ".join(out) + "." if out else "Диски не определились."


def register(reg, device):
    s, n = "string", "number"
    reg.add("device_about", "Что за компьютер у человека: модель, процессор, память, видеокарта, экраны, диски. «Что у меня за комп», «хватит ли мощности для игры». "
            "Данные собираются один раз в фоне; refresh=true собирает заново", device.about, {"refresh": ("boolean", "собрать заново", False)}, timeout=45)
    reg.add("startup_apps", "Что запускается вместе с Windows («почему долго грузится компьютер»). Только читает, ничего не отключает", device.startup_apps, timeout=30)
    reg.add("disk_space", "Свободное место на дисках", device.disks, timeout=10)


RADIO_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
$await = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait($op, $type) { $t = $await.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$null = [Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime]
Wait ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Wait ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$want = '%(kind)s'; $state = '%(state)s'
$found = $false
foreach ($r in $radios) {
  if ($r.Kind -ne $want) { continue }
  $found = $true
  if ($state -eq 'On' -or $state -eq 'Off') {
    $res = Wait ($r.SetStateAsync($state)) ([Windows.Devices.Radios.RadioAccessStatus])
    "$($r.Kind): $($r.State) ($res)"
  } else { "$($r.Kind): $($r.State)" }
}
if (-not $found) { 'none' }
"""

PLANS = {"balanced": ("381b4222-f694-41f0-9685-ff5bb260df2e", "Сбалансированная"),
         "saver": ("a1841308-3541-4fab-bc81-f71556f20b4a", "Экономия энергии"),
         "high": ("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "Высокая производительность")}

DESKTOP_KEYS = {"new": "win+ctrl+d", "next": "win+ctrl+right", "previous": "win+ctrl+left", "close": "win+ctrl+f4", "overview": "win+tab"}

SHORTCUTS = {
    "clipboard_history": ("win+v", "Открыл историю буфера обмена."), "emoji": ("win+.", "Открыл панель эмодзи."),
    "task_manager": ("ctrl+shift+esc", "Открыл диспетчер задач."), "run": ("win+r", "Открыл окно «Выполнить»."),
    "search": ("win+s", "Открыл поиск Windows."), "settings": ("win+i", "Открыл параметры."),
    "action_center": ("win+a", "Открыл быстрые настройки."), "notifications": ("win+n", "Открыл центр уведомлений."),
    "explorer": ("win+e", "Открыл проводник."), "magnifier": ("win+plus", "Включил лупу."), "voice_typing": ("win+h", "Включил голосовой ввод Windows."),
    "project": ("win+p", "Открыл выбор экранов."), "widgets": ("win+w", "Открыл виджеты."),
    "undo": ("ctrl+z", "Отменил."), "redo": ("ctrl+y", "Вернул."), "select_all": ("ctrl+a", "Выделил всё."), "copy": ("ctrl+c", "Скопировал."),
    "paste": ("ctrl+v", "Вставил."), "cut": ("ctrl+x", "Вырезал."), "save": ("ctrl+s", "Сохранил."), "find": ("ctrl+f", "Открыл поиск."),
    "new_tab": ("ctrl+t", "Открыл новую вкладку."), "close_tab": ("ctrl+w", "Закрыл вкладку."), "refresh": ("f5", "Обновил."),
    "reopen_tab": ("ctrl+shift+t", "Вернул закрытую вкладку."), "fullscreen": ("f11", "Переключил полный экран."),
    "next_tab": ("ctrl+tab", "Следующая вкладка."), "prev_tab": ("ctrl+shift+tab", "Предыдущая вкладка."),
}


class Controls:
    """Переключатели системы. Каждый действует сразу и обратим."""

    def __init__(self, ps=powershell, run_cmd=None, hotkey=None):
        from core.util import run as _run
        self.ps, self.run_cmd, self.hotkey = ps, run_cmd or _run, hotkey

    TOAST = r"HKCU\Software\Microsoft\Windows\CurrentVersion\PushNotifications"

    def notifications(self, state="status"):
        """«Не беспокоить»: выключить/включить всплывающие уведомления Windows (как переключатель в Параметрах)."""
        state = str(state or "status").lower().strip()
        if state in ("status", ""):
            code, out = self.run_cmd(["reg", "query", self.TOAST, "/v", "ToastEnabled"], 8)
            if code != 0 or "ToastEnabled" not in out:
                return "Уведомления включены."
            return "Уведомления выключены (не беспокоить)." if out.strip().endswith(("0x0", " 0")) else "Уведомления включены."
        if state not in ("on", "off"):
            return "Ошибка: state = on, off или status."
        code, out = self.run_cmd(["reg", "add", self.TOAST, "/v", "ToastEnabled", "/t", "REG_DWORD", "/d", "1" if state == "on" else "0", "/f"], 8)
        if code != 0:
            return "Не получилось переключить уведомления: " + (out or "").strip()[:100]
        return "Уведомления включены." if state == "on" else "Не беспокою: уведомления выключены."

    def radio(self, kind, state="status"):
        names = {"wifi": ("WiFi", "Wi-Fi"), "вайфай": ("WiFi", "Wi-Fi"), "wi-fi": ("WiFi", "Wi-Fi"), "bluetooth": ("Bluetooth", "Bluetooth"),
                 "блютуз": ("Bluetooth", "Bluetooth")}
        key = names.get(str(kind).lower().strip())
        if not key:
            return "Ошибка: kind = wifi или bluetooth."
        st = {"on": "On", "off": "Off", "status": "status", "toggle": "toggle"}.get(str(state).lower().strip())
        if not st:
            return "Ошибка: state = on, off, toggle или status."
        if st == "toggle":
            code, out = self.ps(RADIO_PS % {"kind": key[0], "state": "status"}, timeout=25)
            st = "Off" if "On" in out else "On"
        code, out = self.ps(RADIO_PS % {"kind": key[0], "state": st}, timeout=25)
        if "none" in out:
            return f"{key[1]} на этом компьютере не нашёл."
        if "Denied" in out:
            return f"Windows не разрешила менять {key[1]} (DeniedBy…). Переключи в быстрых настройках, а в Параметры → Конфиденциальность → Радио разреши доступ."
        if code != 0 or "Error" in out:
            return f"Не получилось переключить {key[1]}: Windows не дала доступ."
        if st == "status":
            return f"{key[1]} {'включён' if 'On' in out else 'выключен'}."
        return f"{key[1]} {'включил' if st == 'On' else 'выключил'}."

    def power_plan(self, plan="status"):
        key = str(plan).lower().strip()
        key = {"экономия": "saver", "экономный": "saver", "saver": "saver", "баланс": "balanced", "сбалансированная": "balanced",
               "balanced": "balanced", "производительность": "high", "максимальная": "high", "high": "high", "turbo": "high"}.get(key, key)
        if key == "status":
            code, out = self.run_cmd(["powercfg", "/getactivescheme"], 8)
            return ("Схема питания: " + out.split("(")[-1].split(")")[0] + ".") if "(" in out else "Схему питания определить не удалось."
        if key not in PLANS:
            return "Ошибка: plan = saver, balanced или high."
        code, out = self.run_cmd(["powercfg", "/setactive", PLANS[key][0]], 8)
        if code != 0:
            return f"Схема «{PLANS[key][1]}» на этом компьютере недоступна."
        return f"Включил схему питания «{PLANS[key][1]}»."

    def virtual_desktop(self, action):
        combo = DESKTOP_KEYS.get(str(action).lower().strip())
        if not combo:
            return "Ошибка: action = new, next, previous, close или overview."
        self.hotkey(combo)
        return {"new": "Создал новый рабочий стол.", "next": "Следующий рабочий стол.", "previous": "Предыдущий рабочий стол.",
                "close": "Закрыл рабочий стол.", "overview": "Показал все рабочие столы."}[str(action).lower().strip()]

    def shortcut(self, name):
        item = SHORTCUTS.get(str(name).lower().strip().replace(" ", "_"))
        if not item:
            return "Ошибка: name из списка: " + ", ".join(SHORTCUTS)
        self.hotkey(item[0])
        return item[1]


def register_controls(reg, ctl):
    s = "string"
    reg.add("radio", "Wi-Fi и Bluetooth: включить, выключить, переключить или узнать состояние. «Выключи блютуз», «включи вайфай»", ctl.radio,
            {"kind": (s, "wifi или bluetooth", True), "state": (s, "on, off, toggle или status", False)}, timeout=40)
    reg.add("notifications", "Уведомления Windows: off — «не беспокоить» (всплывающие окна не мешают), on — вернуть, status. «Не беспокоить», «включи уведомления»",
            ctl.notifications, {"state": (s, "on, off или status", False)}, timeout=12)
    reg.add("power_plan", "Схема питания: saver (экономия), balanced, high (производительность) или status. «Включи режим производительности»", ctl.power_plan,
            {"plan": (s, "saver, balanced, high или status", False)}, timeout=15)
    reg.add("virtual_desktop", "Виртуальные рабочие столы: new, next, previous, close, overview. «Создай новый рабочий стол», «перейди на следующий стол»",
            ctl.virtual_desktop, {"action": (s, "new, next, previous, close или overview", True)})
    reg.add("shortcut", "Быстрое системное действие: " + ", ".join(SHORTCUTS) + ". «Открой историю буфера», «отмени», «верни вкладку»",
            ctl.shortcut, {"name": (s, "название действия", True)})
