"""Один экземпляр, горячие клавиши, автозапуск, значок в трее."""
import ctypes
import logging
import os
import threading
from ctypes import wintypes

from core import paths
from core.util import IS_WINDOWS

log = logging.getLogger("system")


class SingleInstance:
    """Mutex + event: повторный запуск показывает уже открытое окно."""

    def __init__(self):
        self.first, self.event = True, None
        if not IS_WINDOWS:
            return
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = k.CreateEventW.restype = wintypes.HANDLE
        self._k = k
        self.mutex = k.CreateMutexW(None, False, "Local\\JayAssistantMutex")
        self.first = ctypes.get_last_error() != 183          # ERROR_ALREADY_EXISTS
        self.event = k.CreateEventW(None, False, False, "Local\\JayAssistantShow")

    def signal(self):
        if self.event:
            self._k.SetEvent(wintypes.HANDLE(self.event))

    def watch(self, callback, stop):
        def work():
            while not stop.is_set():
                if self._k.WaitForSingleObject(wintypes.HANDLE(self.event), 500) == 0:
                    callback()

        if self.event:
            threading.Thread(target=work, daemon=True).start()


MODS = {"alt": 0x0001, "ctrl": 0x0002, "control": 0x0002, "shift": 0x0004, "win": 0x0008}
NAMED = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}


def parse_combo(text):
    """«ctrl+alt+j» → (модификаторы, код клавиши) или None. Обязательно хотя бы один модификатор: одиночную клавишу занимать нельзя."""
    parts = [p.strip().lower() for p in str(text or "").replace(" ", "").split("+") if p.strip()]
    if len(parts) < 2:
        return None
    mods, key = 0, parts[-1]
    for p in parts[:-1]:
        if p not in MODS:
            return None
        mods |= MODS[p]
    if len(key) == 1 and key.isalnum() and key.isascii():
        code = ord(key.upper())
    elif key in NAMED:
        code = NAMED[key]
    elif key[:1] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        code = 0x6F + int(key[1:])
    else:
        return None
    return mods, code


class Hotkeys:
    """Ctrl+Alt+J всегда; Esc занимается только пока ассистент отвечает, чтобы не отнимать клавишу у системы."""
    WM_HOTKEY, WM_BUSY, WM_QUIT, WM_REBIND = 0x0312, 0x8001, 0x0012, 0x8002

    def __init__(self, on_call, on_escape, combo="ctrl+alt+j"):
        self.on_call, self.on_escape = on_call, on_escape
        self.combo = combo
        self.thread_id = None
        self.status = "off"                     # ok | busy (занята другой программой) | bad (не разобрать) | off

    def start(self):
        if IS_WINDOWS:
            threading.Thread(target=self._loop, daemon=True).start()

    def _register(self, user32):
        if not self.combo:
            self.status = "off"
            return
        parsed = parse_combo(self.combo)
        if not parsed:
            self.status = "bad"
            log.warning("сочетание клавиш «%s» не разобрать", self.combo)
        elif not user32.RegisterHotKey(None, 1, parsed[0] | 0x4000, parsed[1]):
            self.status = "busy"
            log.warning("%s занято другой программой", self.combo)
        else:
            self.status = "ok"

    def rebind(self, combo):
        """Новое сочетание применяется сразу, без перезапуска."""
        self.combo = str(combo or "")
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, self.WM_REBIND, 0, 0)
        elif not self.combo:
            self.status = "off"
        elif not parse_combo(self.combo):
            self.status = "bad"

    def busy(self, value):
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, self.WM_BUSY, int(value), 0)

    def _loop(self):
        user32 = ctypes.windll.user32
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)      # создаёт очередь сообщений
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        self._register(user32)
        escape = False
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY:
                action = self.on_call if msg.wParam == 1 else self.on_escape
                threading.Thread(target=action, daemon=True).start()
            elif msg.message == self.WM_REBIND:
                user32.UnregisterHotKey(None, 1)
                self._register(user32)
            elif msg.message == self.WM_BUSY:
                if msg.wParam and not escape:
                    escape = bool(user32.RegisterHotKey(None, 2, 0x4000, 0x1B))
                elif not msg.wParam and escape:
                    user32.UnregisterHotKey(None, 2)
                    escape = False


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command() -> str:
    """С Windows Джей стартует тихо, в трее (--tray): слушает «Джей», окно не вылезает на экран при каждом входе."""
    return f'"{paths.HOME / "Jay.exe"}" --tray'


def set_autostart(enabled: bool):
    if not IS_WINDOWS:
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "Jay", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, "Jay")
            except FileNotFoundError:
                pass


COLORS = {"IDLE": (150, 156, 168), "LISTENING": (90, 200, 255), "RECOGNIZING": (170, 140, 255),
          "THINKING": (255, 190, 80), "SPEAKING": (110, 230, 160), "DIALOG": (140, 190, 220)}
TITLES = {"IDLE": "жду «Джей»", "LISTENING": "слушаю", "RECOGNIZING": "распознаю", "THINKING": "думаю",
          "SPEAKING": "говорю", "DIALOG": "можно без имени"}


def icon_image(state="IDLE", size=64):
    """Значок JΛY: тёмная скруглённая плитка, светящееся кольцо (шар Джея) и знак Λ из названия.
    Цвет кольца показывает состояние (в трее), у значка приложения он голубой."""
    from PIL import Image, ImageDraw, ImageFilter

    k = 4                                              # рисуем крупно и уменьшаем: гладкие края
    n = size * k
    color = COLORS.get(state, COLORS["IDLE"])
    if state == "DIALOG":
        color = (64, 156, 255)
    image = Image.new("RGBA", (n, n), (0, 0, 0, 0))

    tile = Image.new("RGBA", (n, n), (0, 0, 0, 0))     # плитка с вертикальным градиентом
    grad = Image.new("RGBA", (1, n))
    for y in range(n):
        v = int(38 - 26 * y / n)
        grad.putpixel((0, y), (v, v + 1, v + 4, 255))
    tile.paste(grad.resize((n, n)))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), radius=int(n * .23), fill=255)
    image.paste(tile, (0, 0), mask)

    c, ring_r, w = n / 2, n * .335, max(k * 2, int(n * .06))
    small = size <= 24
    if not small:                                      # мягкое свечение под кольцом
        glow = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse((c - ring_r, c - ring_r, c + ring_r, c + ring_r), outline=color + (210,), width=w * 2)
        glow = glow.filter(ImageFilter.GaussianBlur(n * .035))
        image = Image.alpha_composite(image, glow)
    draw = ImageDraw.Draw(image)
    draw.ellipse((c - ring_r, c - ring_r, c + ring_r, c + ring_r), outline=color + (255,), width=w)

    # Λ: два штриха с круглыми концами
    lw = max(k * 2, int(n * (.085 if small else .07)))
    top, bottom, half = c - n * .17, c + n * .15, n * .15
    pts = [(c - half, bottom), (c, top), (c + half, bottom)]
    for p, q in ((pts[0], pts[1]), (pts[1], pts[2])):
        draw.line([p, q], fill=(245, 245, 247, 255), width=lw)
    for x, y in pts:
        draw.ellipse((x - lw / 2, y - lw / 2, x + lw / 2, y + lw / 2), fill=(245, 245, 247, 255))
    if not small:                                      # точка-«шар» над вершиной
        d = n * .028
        draw.ellipse((c - d, c - ring_r * .80 - d, c + d, c - ring_r * .80 + d), fill=color + (255,))
    out = image.resize((size, size), Image.LANCZOS)
    return out


def enable_dpi_awareness():
    """Делает процесс «системно-масштабируемым» ДО создания окон: иначе координаты курсора, окон и питомца расходятся
    (питомец «падает» мимо пола, окна съезжают). Повторный вызов безвреден."""
    if not IS_WINDOWS:
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def set_window_icon(hwnd):
    """Значок окна для панели задач и Alt+Tab (иначе у окна pywebview значок Python). Без ошибок наружу."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        ico = str(paths.HOME / "jay.ico")
        if not os.path.exists(ico):
            return False
        for kind, size in ((1, 32), (0, 16)):                # ICON_BIG, ICON_SMALL; LR_LOADFROMFILE = 0x10
            handle = user32.LoadImageW(None, ico, 1, size, size, 0x10)
            if handle:
                user32.SendMessageW(hwnd, 0x80, kind, handle)  # WM_SETICON
        return True
    except Exception:
        log.exception("значок окна")
        return False


class Tray:
    def __init__(self, on_show, on_call, on_quit):
        self.icon, self.state = None, "IDLE"
        self.handlers = (on_show, on_call, on_quit)

    def start(self):
        try:
            import pystray

            show, call, quit_ = self.handlers
            menu = pystray.Menu(pystray.MenuItem(f"Открыть {paths.APP_TITLE}", lambda: show(), default=True),
                                pystray.MenuItem("Слушать (Ctrl+Alt+J)", lambda: call()),
                                pystray.MenuItem("Выход", lambda: quit_()))
            self.icon = pystray.Icon("Jay", icon_image(), paths.APP_TITLE, menu)
            self.icon.run_detached()
        except Exception:
            log.exception("трей не запущен")

    def update(self, state, note=""):
        if self.icon:
            try:
                self.icon.icon = icon_image(state)
                self.icon.title = f"{paths.APP_TITLE} — {note or TITLES.get(state, state)}"[:120]
            except Exception:
                log.exception("трей")

    def stop(self):
        if self.icon:
            self.icon.stop()
