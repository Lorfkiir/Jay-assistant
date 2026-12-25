"""Тонкие обёртки над Windows."""
import csv
import io
import os
import time
import webbrowser

import ctypes
from ctypes import wintypes

from core.paths import APP_TITLE
from core.util import IS_WINDOWS, powershell, run


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class SHQUERYRBINFO(ctypes.Structure):
    _pack_ = 1                                   # в заголовках Windows структура объявлена с pack(1): cbSize = 20, иначе вернётся E_INVALIDARG
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def need_windows():
    if not IS_WINDOWS:
        raise RuntimeError("эта функция работает только в Windows")


def launch(target: str):
    need_windows()
    os.startfile(target)  # noqa: S606  (файл, ярлык, URI или программа из PATH)


def open_url(url: str):
    if IS_WINDOWS:
        os.startfile(url)
    else:
        webbrowser.open(url)


VK = {"next": 0xB0, "previous": 0xB1, "stop": 0xB2, "play_pause": 0xB3}


EXTENDED = {0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xB7,
            0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C}


def press(*codes):
    """Нажать клавиши вместе. Для медиаклавиш и стрелок передаётся скан-код и флаг «расширенная» —
    без них часть плееров и браузеров нажатие игнорирует."""
    need_windows()
    import time

    user32 = ctypes.windll.user32

    def key(code, up):
        flags = (1 if code in EXTENDED else 0) | (2 if up else 0)
        user32.keybd_event(code, user32.MapVirtualKeyW(code, 0) & 0xFF, flags, 0)

    for code in codes:
        key(code, False)
    time.sleep(0.03)
    for code in reversed(codes):
        key(code, True)


def processes():
    need_windows()
    _, out = run(["tasklist", "/fo", "csv", "/nh"])
    return {row[0].lower() for row in csv.reader(io.StringIO(out)) if row}


def kill(process: str):
    need_windows()
    code, _ = run(["taskkill", "/IM", process])           # мягко
    if code != 0:
        code, out = run(["taskkill", "/F", "/IM", process])
        if code != 0:
            raise RuntimeError(out.strip()[:200])


def _com():
    need_windows()
    import comtypes

    comtypes.CoInitialize()


def endpoint_volume():
    _com()
    from pycaw.pycaw import AudioUtilities

    speakers = AudioUtilities.GetSpeakers()
    if hasattr(speakers, "EndpointVolume"):
        return speakers.EndpointVolume
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def output_devices():
    """[(id, имя)] активных устройств вывода."""
    _com()
    from pycaw.pycaw import AudioUtilities

    out = []
    for d in AudioUtilities.GetAllDevices():
        if str(d.id).startswith("{0.0.0.") and "Active" in str(d.state) and d.FriendlyName:
            out.append((d.id, d.FriendlyName))
    return out


def set_default_output(device_id: str):
    """Неофициальный интерфейс IPolicyConfig: официального способа в Windows нет."""
    _com()
    from ctypes import HRESULT, c_int, c_void_p
    from ctypes.wintypes import LPCWSTR

    import comtypes

    class IPolicyConfig(comtypes.IUnknown):
        _iid_ = comtypes.GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
        _methods_ = [comtypes.COMMETHOD([], HRESULT, f"_unused{i}", (["in"], c_void_p, "p")) for i in range(10)] + [
            comtypes.COMMETHOD([], HRESULT, "SetDefaultEndpoint", (["in"], LPCWSTR, "id"), (["in"], c_int, "role"))]

    policy = comtypes.CoCreateInstance(comtypes.GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}"), IPolicyConfig,
                                       comtypes.CLSCTX_ALL)
    for role in (0, 1, 2):
        policy.SetDefaultEndpoint(device_id, role)


# ---------------------------------------------------------------- окна и системные действия
KEYS = {"win": 0x5B, "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "tab": 0x09, "esc": 0x1B, "enter": 0x0D,
        "space": 0x20, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "delete": 0x2E, "home": 0x24,
        "end": 0x23, ".": 0xBE, "plus": 0xBB, "minus": 0xBD, "pageup": 0x21, "pagedown": 0x22, "prtsc": 0x2C, "backspace": 0x08, "insert": 0x2D, ",": 0xBC, "/": 0xBF, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, "-": 0xBD, "=": 0xBB, "`": 0xC0}
KEYS.update({f"f{n}": 0x6F + n for n in range(1, 25)})              # F1..F24


def hotkey(combo: str):
    """'win+d', 'ctrl+shift+esc', 'alt+tab'."""
    codes = []
    for part in str(combo).lower().replace(" ", "").split("+"):
        if part in KEYS:
            codes.append(KEYS[part])
        elif len(part) == 1 and part.isascii() and part.isalnum():     # кириллица дала бы чужой код клавиши (ctrl+с → Page Up)
            codes.append(ord(part.upper()))
        else:
            raise ValueError(f"неизвестная клавиша «{part}»")
    if not codes or len(codes) > 4:
        raise ValueError("нужно от 1 до 4 клавиш")
    press(*codes)


def windows(open_only=False, names=True):
    """[(hwnd, заголовок, процесс)] видимых окон верхнего уровня, сверху вниз. Окно Jay не включается.
    open_only — без свёрнутых; names=False — не искать имя процесса (быстрее, нужно только для геометрии)."""
    need_windows()

    user32, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):    # 4 = GW_OWNER
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        cloaked = wintypes.DWORD()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
            return True                               # окна-призраки (UWP в фоне, другие рабочие столы)
        if open_only and user32.IsIconic(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ""
        handle = kernel.OpenProcess(0x1000, False, pid.value) if names else None
        if handle:
            size = wintypes.DWORD(520)
            path = ctypes.create_unicode_buffer(520)
            if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                name = os.path.basename(path.value)
            kernel.CloseHandle(handle)
        if buf.value not in ("Program Manager", APP_TITLE):
            out.append((hwnd, buf.value, name))
        return True

    user32.EnumWindows(each, 0)
    return out


def window_action(hwnd: int, action: str):
    need_windows()

    user32 = ctypes.windll.user32
    if action == "minimize":
        user32.ShowWindow(hwnd, 6)
    elif action == "maximize":
        user32.ShowWindow(hwnd, 3)
    elif action == "restore":
        user32.ShowWindow(hwnd, 9)
    elif action == "focus":
        user32.ShowWindow(hwnd, 9)
        user32.keybd_event(0x12, 0, 0, 0)            # Alt снимает запрет Windows на смену активного окна
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
    elif action == "close":
        user32.PostMessageW(hwnd, 0x10, 0, 0)        # WM_CLOSE: программа сама спросит про сохранение
    else:
        raise ValueError("действие: minimize, maximize, restore, focus, close")


def work_areas():
    """Рабочие области мониторов (без панели задач): [(left, top, right, bottom)], основной монитор первым."""
    need_windows()

    user32 = ctypes.windll.user32

    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def each(monitor, _dc, _rect, _param):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            w = info.rcWork
            found.append((bool(info.dwFlags & 1), (w.left, w.top, w.right, w.bottom)))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    found.sort(key=lambda m: (not m[0], m[1][0], m[1][1]))
    return [area for _, area in found]


def move_window(hwnd: int, rect):
    """Ставит окно в прямоугольник (x, y, w, h), учитывая невидимые рамки Windows 10/11."""
    need_windows()

    user32 = ctypes.windll.user32
    x, y, w, h = [int(v) for v in rect]
    user32.ShowWindow(hwnd, 9)                                      # из максимизации/сворачивания
    flags = 0x0004 | 0x0040                                         # без смены порядка, показать
    user32.SetWindowPos(hwnd, 0, x, y, w, h, flags)
    outer, frame = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(outer))
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(frame), ctypes.sizeof(frame)) == 0:
        dl, dt = frame.left - outer.left, frame.top - outer.top
        dr, db = outer.right - frame.right, outer.bottom - frame.bottom
        user32.SetWindowPos(hwnd, 0, x - dl, y - dt, w + dl + dr, h + dt + db, flags)


def own_window(title: str) -> int:
    """Окно самого Джея: по заголовку, а если не нашлось — любое видимое окно верхнего уровня нашего процесса."""
    need_windows()

    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, title)
    if hwnd:
        return hwnd
    found, mine = [], os.getpid()

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value == mine and user32.IsWindowVisible(handle) and not user32.GetWindow(handle, 4):   # 4 = GW_OWNER
            rect = wintypes.RECT()
            user32.GetWindowRect(handle, ctypes.byref(rect))
            if rect.right - rect.left >= 100:
                found.append(handle)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else 0


def set_topmost(title: str, enable: bool):
    """Поверх всех окон средствами Windows (надёжнее, чем одно свойство окна)."""
    need_windows()

    user32 = ctypes.windll.user32
    hwnd = own_window(title)
    if hwnd:
        # HWND_TOPMOST = -1, HWND_NOTOPMOST = -2; флаги: без размера, без перемещения, без активации
        user32.SetWindowPos(hwnd, -1 if enable else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    return bool(hwnd)


CF_UNICODETEXT = 13


def _clipboard_api():
    """Свои экземпляры user32/kernel32 с точными типами (64-битные дескрипторы): общий windll не меняем."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.OpenClipboard.argtypes, user32.OpenClipboard.restype = [wintypes.HWND], wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes, user32.IsClipboardFormatAvailable.restype = [wintypes.UINT], wintypes.BOOL
    user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [wintypes.UINT], wintypes.HANDLE
    user32.SetClipboardData.argtypes, user32.SetClipboardData.restype = [wintypes.UINT, wintypes.HANDLE], wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes, kernel32.GlobalAlloc.restype = [wintypes.UINT, ctypes.c_size_t], wintypes.HANDLE
    kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [wintypes.HANDLE], ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes, kernel32.GlobalUnlock.restype = [wintypes.HANDLE], wintypes.BOOL
    kernel32.GlobalFree.argtypes, kernel32.GlobalFree.restype = [wintypes.HANDLE], wintypes.HANDLE
    return user32, kernel32


def _open_clipboard(user32, attempts=10):
    for _ in range(attempts):                    # буфер на мгновение бывает занят другой программой
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.03)
    return False


def get_clipboard():
    """Текст из буфера обмена. None — там не текст (картинка, файлы) или буфер занят: так вызывающий не затрёт чужое содержимое."""
    need_windows()
    user32, kernel32 = _clipboard_api()
    if not _open_clipboard(user32):
        return None
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        pointer = kernel32.GlobalLock(handle) if handle else None
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard(text: str):
    need_windows()
    user32, kernel32 = _clipboard_api()
    data = (str(text) + "\0").encode("utf-16le")
    handle = kernel32.GlobalAlloc(0x0002, len(data))                       # GMEM_MOVEABLE
    if not handle:
        raise OSError("нет памяти для буфера обмена")
    pointer = kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    kernel32.GlobalUnlock(handle)
    if not _open_clipboard(user32):
        kernel32.GlobalFree(handle)
        raise OSError("буфер обмена занят другой программой")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise OSError("не удалось записать в буфер обмена")
    finally:
        user32.CloseClipboard()


def lock():
    need_windows()

    ctypes.windll.user32.LockWorkStation()


def power(action: str, delay: int = 30):
    need_windows()
    if action == "sleep":
        if not ctypes.WinDLL("powrprof").SetSuspendState(0, 0, 0):          # (гибернация, принудительно, без будильников)
            raise RuntimeError("Windows не смогла уйти в сон")
        return
    commands = {"shutdown": ["shutdown", "/s", "/t", str(max(0, int(delay)))], "restart": ["shutdown", "/r", "/t", str(max(0, int(delay)))],
                "hibernate": ["shutdown", "/h"], "cancel": ["shutdown", "/a"]}
    if action not in commands:
        raise ValueError("действие: sleep, hibernate, shutdown, restart, cancel")
    code, out = run(commands[action])
    if code != 0 and action != "cancel":                                    # «отменять нечего» для cancel — не ошибка
        raise RuntimeError(f"Windows отказала: {out.strip()[:120] or code}")


def signout():
    need_windows()
    code, out = run(["shutdown", "/l"])
    if code != 0:
        raise RuntimeError(f"Windows отказала: {out.strip()[:120] or code}")


def brightness(level=None):
    need_windows()
    if level is None:
        code, out = powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")
        return int(out.strip()) if code == 0 and out.strip().isdigit() else None
    level = max(0, min(100, int(level)))
    code, out = powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
                           f".WmiSetBrightness(1,{level})")
    if code != 0:
        raise RuntimeError("яркость не меняется (внешний монитор или нет драйвера)")
    return level


def dark_mode(enable: bool):
    need_windows()
    value = 0 if enable else 1
    for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
        run(["reg", "add", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "/v", name,
             "/t", "REG_DWORD", "/d", str(value), "/f"])


def recycle_info():
    """(предметов, байт) в корзине или None, если узнать не удалось."""
    if not IS_WINDOWS:
        return None
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
        return int(info.i64NumItems), int(info.i64Size)
    return None


def recycle_items():
    """Сколько предметов в корзине (None — не удалось узнать)."""
    info = recycle_info()
    return None if info is None else info[0]


def empty_recycle_bin():
    """True — корзина пуста (очищена сейчас или уже была пуста), False — реально не вышло.
    Раньше успех судили по коду PowerShell: он бывает ненулевым, даже когда корзина очистилась, и Джей говорил «не удалось»."""
    need_windows()

    before = recycle_items()
    if before == 0:
        return True
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)      # без подтверждения, окна и звука; код возврата ненадёжен
    after = recycle_items()
    if after == 0:
        return True
    if after is None:                                              # проверить нельзя: запасной путь через PowerShell и повторная проверка
        code, _ = powershell("Clear-RecycleBin -Force -ErrorAction SilentlyContinue", 30)
        return code == 0                                 # проверить содержимое нельзя: верим коду запасного пути
    powershell("Clear-RecycleBin -Force -ErrorAction SilentlyContinue", 30)
    return recycle_items() == 0


def mic_mute(enable: bool):
    _com()
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL

    mic = AudioUtilities.GetMicrophone()
    interface = mic.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    cast(interface, POINTER(IAudioEndpointVolume)).SetMute(1 if enable else 0, None)


def fullscreen_active():
    """True, если поверх всего окно «на весь экран» (игра, видео): питомец в это время прячется."""
    need_windows()

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, cls, 64)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return False

    mon_from_window = ctypes.WinDLL("user32").MonitorFromWindow           # свой экземпляр: общий windll не трогаем, иначе ломается work_areas
    mon_from_window.restype = wintypes.HANDLE
    mon_from_window.argtypes = [wintypes.HWND, wintypes.DWORD]
    mon = mon_from_window(hwnd, 2)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return False
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    m = info.rcMonitor
    return rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom


def user_idle_seconds():
    """Сколько секунд пользователь ничего не нажимал и не двигал мышью."""
    need_windows()

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = Info()
    info.cbSize = ctypes.sizeof(Info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    ctypes.windll.kernel32.GetTickCount.restype = wintypes.DWORD
    return max(0.0, ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000)


def battery():
    """(процент заряда или None, на зарядке ли). У настольных ПК без батареи — (None, True)."""
    need_windows()

    class Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

    st = Status()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None, True
    pct = None if st.BatteryLifePercent == 255 or st.BatteryFlag & 128 else int(st.BatteryLifePercent)
    return pct, st.ACLineStatus != 0


def foreground_process():
    """Имя программы (например chrome.exe), в которой человек работает прямо сейчас; '' если не определить. Окно самого Джея не считается."""
    need_windows()

    user32, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    if buf.value == APP_TITLE:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(520)
        path = ctypes.create_unicode_buffer(520)
        return os.path.basename(path.value) if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else ""
    finally:
        kernel.CloseHandle(handle)


def foreground_title():
    """Заголовок окна, в котором человек работает сейчас ('' если не определить)."""
    need_windows()

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return "" if buf.value == APP_TITLE else buf.value


def memory_status():
    """(занято %, всего ГБ, свободно ГБ)."""
    need_windows()

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "avail", "tp", "ap", "tv", "av", "ev")]

    mem = Status()
    mem.length = ctypes.sizeof(mem)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
    return int(mem.load), mem.total / 2**30, mem.avail / 2**30


def cpu_times():
    """(простой, ядро, пользователь) в условных тиках; загрузка процессора считается по разности двух замеров."""
    need_windows()

    idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
    return tuple((t.dwHighDateTime << 32) | t.dwLowDateTime for t in (idle, kern, user))


def uptime_seconds():
    need_windows()

    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    return ctypes.windll.kernel32.GetTickCount64() / 1000


def display_off():
    """Погасить экран (компьютер продолжает работать: музыка и загрузки не прерываются). Включится от движения мыши."""
    need_windows()

    ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)         # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, выкл.


def awake_flags(on):
    """Не давать компьютеру и экрану засыпать, пока вызвавший поток жив (SetThreadExecutionState действует на поток)."""
    need_windows()

    ES_CONTINUOUS, ES_SYSTEM, ES_DISPLAY = 0x80000000, 0x1, 0x2
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM | ES_DISPLAY if on else ES_CONTINUOUS)


def wheel(clicks):
    """Прокрутка колёсиком под курсором: clicks > 0 — вверх, < 0 — вниз (один клик = одна «засечка» мыши)."""
    need_windows()

    ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(clicks) * 120 & 0xFFFFFFFF, 0)       # MOUSEEVENTF_WHEEL


def app_sessions():
    """[(имя процесса в нижнем регистре, SimpleAudioVolume)] программ, у которых есть звуковая сессия."""
    _com()
    from pycaw.pycaw import AudioUtilities

    out = []
    for s in AudioUtilities.GetAllSessions():
        try:
            if s.Process:
                out.append((s.Process.name().lower(), s.SimpleAudioVolume))
        except Exception:
            continue
    return out
