"""Положение и размер окна Джея. Окно без рамки, поэтому ручки по краям и перетаскивание за шапку рисует сам интерфейс,
а сюда приходят только смещения мыши. Здесь же считается геометрия (чистая функция — легко проверить) и запоминается
размер между запусками. Окно двигается и растягивается напрямую средствами Windows: так не зависим от пересчёта
масштаба внутри pywebview."""
import logging

log = logging.getLogger("frame")

MIN_W, MIN_H = 340, 420            # логические пиксели
DEFAULT_W, DEFAULT_H = 420, 620
MODES = ("move", "n", "s", "e", "w", "ne", "nw", "se", "sw")
KEEP = 90                          # сколько шапки должно оставаться на экране, чтобы окно можно было вернуть


def moved(rect, mode, dx, dy, ratio=1.0, work=None):
    """rect = (x, y, w, h) в физических пикселях в момент начала жеста; dx, dy — смещение мыши с начала жеста.
    Возвращает новый (x, y, w, h)."""
    if mode not in MODES:
        return tuple(rect)
    x, y, w, h = rect
    ratio = max(.5, float(ratio or 1))
    min_w, min_h = MIN_W * ratio, MIN_H * ratio
    max_w = max_h = 1e9
    if work:
        max_w, max_h = max(min_w, work[2] - work[0]), max(min_h, work[3] - work[1])
    right, bottom = x + w, y + h
    if mode == "move":
        x, y = x + dx, y + dy
    else:
        if "e" in mode:
            w = min(max_w, max(min_w, w + dx))
        if "w" in mode:
            w = min(max_w, max(min_w, w - dx))
            x = right - w
        if "s" in mode:
            h = min(max_h, max(min_h, h + dy))
        if "n" in mode:
            h = min(max_h, max(min_h, h - dy))
            y = bottom - h
    if work:
        keep = KEEP * ratio
        x = max(work[0] - w + keep, min(work[2] - keep, x))
        y = max(work[1], min(work[3] - keep * .6, y))
    return int(round(x)), int(round(y)), int(round(w)), int(round(h))


class WindowsBackend:
    """Настоящее окно Windows: прямоугольник и монитор через user32."""

    def __init__(self, title, window=None):
        self.title, self.window, self._hwnd = title, window, 0

    def hwnd(self):
        """Окно ищем надёжнее всего через сам pywebview (его форма), потом по заголовку и по процессу."""
        import ctypes

        if self._hwnd and ctypes.windll.user32.IsWindow(self._hwnd):
            return self._hwnd
        found = 0
        try:
            found = int(self.window.native.Handle.ToInt64())
        except Exception:
            pass
        if not found:
            from tools import win

            found = win.own_window(self.title)
        self._hwnd = found or 0
        if not found:
            log.warning("окно Джея не найдено: перемещение и размер недоступны")
        return self._hwnd

    def cursor(self):
        """Положение курсора в тех же пикселях, что и у окна: пересчёт масштаба интерфейсом не нужен."""
        import ctypes
        from ctypes import wintypes

        pt = wintypes.POINT()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return None
        return pt.x, pt.y

    def get_rect(self):
        import ctypes
        from ctypes import wintypes

        hwnd = self.hwnd()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
            return None
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top

    def set_rect(self, x, y, w, h):
        import ctypes

        hwnd = self.hwnd()
        if hwnd:
            ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(hwnd), None, int(x), int(y), int(w), int(h), 0x0004 | 0x0010)     # без смены порядка и фокуса

    def ratio(self):
        import ctypes

        hwnd = self.hwnd()
        try:
            return max(1.0, ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd)) / 96) if hwnd else 1.0
        except Exception:
            return 1.0

    def work_area(self, rect):
        from tools import win

        cx, cy = rect[0] + rect[2] // 2, rect[1] + rect[3] // 2
        try:
            areas = win.work_areas()
        except Exception:
            log.exception("рабочая область экрана")             # без неё окно всё равно двигается, просто без границ
            return None
        for a in areas:
            if a[0] <= cx < a[2] and a[1] <= cy < a[3]:
                return a
        return areas[0] if areas else None


class WebviewBackend:
    """Запасной путь вне Windows (разработка): окно pywebview двигается его собственными методами."""

    def __init__(self, window):
        self.window = window

    def get_rect(self):
        w = self.window
        return int(w.x), int(w.y), int(w.width), int(w.height)

    def set_rect(self, x, y, w, h):
        self.window.resize(int(w), int(h))
        self.window.move(int(x), int(y))

    def ratio(self):
        return 1.0

    def work_area(self, rect):
        return None


class Frame:
    def __init__(self, backend, config, default=(DEFAULT_W, DEFAULT_H)):
        self.backend, self.config, self.default = backend, config, default
        self.start = self.cursor0 = None

    def begin(self):
        self.start = self.backend.get_rect()
        self.cursor0 = self.backend.cursor() if hasattr(self.backend, "cursor") else None
        return bool(self.start)

    def apply(self, mode, dx, dy):
        """dx, dy — смещение мыши в физических пикселях от начала жеста."""
        if not self.start and not self.begin():
            return False
        if self.cursor0 and hasattr(self.backend, "cursor"):          # свой замер точнее: те же пиксели, что у окна
            now = self.backend.cursor()
            if now:
                dx, dy = now[0] - self.cursor0[0], now[1] - self.cursor0[1]
        rect = moved(self.start, mode, float(dx), float(dy), self.backend.ratio(), self.backend.work_area(self.start))
        self.backend.set_rect(*rect)
        return True

    def end(self):
        """Жест закончен: размер и место запоминаются."""
        rect = self.backend.get_rect()
        self.start = self.cursor0 = None
        if rect:
            self.save(rect)
        return bool(rect)

    def save(self, rect):
        ratio = self.backend.ratio()
        self.config.set("window", {"x": rect[0], "y": rect[1], "w": rect[2], "h": rect[3], "ratio": round(ratio, 2)})

    def reset(self):
        """Двойной щелчок по шапке: обычный размер, окно остаётся на месте."""
        rect = self.backend.get_rect()
        if not rect:
            return False
        ratio = self.backend.ratio()
        w, h = round(self.default[0] * ratio), round(self.default[1] * ratio)
        work = self.backend.work_area(rect)
        new = moved((rect[0], rect[1], w, h), "move", 0, 0, ratio, work)
        self.backend.set_rect(*new)
        self.save(new)
        return True

    def fit(self, width, height):
        """Окно может только вырасти (в логических пикселях), чтобы уместить карточку, таблицу или сводку.
        Не уменьшается само, не вылезает за рабочую область (при нужде сдвигается влево/вверх) и не трогается во время жеста мыши."""
        if self.start:
            return False
        rect = self.backend.get_rect()
        if not rect:
            return False
        ratio = self.backend.ratio()
        work = self.backend.work_area(rect)
        x, y, w, h = rect
        nw = max(w, round(float(width or 0) * ratio))
        nh = max(h, round(float(height or 0) * ratio))
        if work:
            nw, nh = min(nw, work[2] - work[0]), min(nh, work[3] - work[1])
            x = max(work[0], min(x, work[2] - nw))
            y = max(work[1], min(y, work[3] - nh))
        if (nw, nh) == (w, h):
            return False
        self.backend.set_rect(x, y, nw, nh)
        self.save((x, y, nw, nh))
        return True

    def restore(self):
        """При запуске: вернуть сохранённый размер и место, если они ещё на экране."""
        saved = self.config.get("window")
        rect = self.backend.get_rect()
        if not isinstance(saved, dict) or not rect:
            return False
        try:
            ratio = self.backend.ratio()
            scale = ratio / float(saved.get("ratio") or 1)
            w, h = round(float(saved["w"]) * scale), round(float(saved["h"]) * scale)
            x, y = int(saved["x"]), int(saved["y"])
        except (KeyError, TypeError, ValueError):
            return False
        work = self.backend.work_area((x, y, w, h))
        new = moved((x, y, w, h), "move", 0, 0, ratio, work)
        if work and not (work[0] - w < x < work[2] and work[1] <= y < work[3]):
            new = (rect[0], rect[1], new[2], new[3])                # монитор пропал — остаёмся на месте, но размер вернём
        self.backend.set_rect(*new)
        return True
