"""Инструменты управления Windows: окна, питание, буфер, клавиши, папки, предпочтения."""
import os
import time
from pathlib import Path

from . import layout as grid
from .apps import norm

FOLDERS = {"загрузки": "Downloads", "downloads": "Downloads", "документы": "Documents", "documents": "Documents",
           "рабочий стол": "Desktop", "desktop": "Desktop", "картинки": "Pictures", "изображения": "Pictures",
           "фото": "Pictures", "pictures": "Pictures", "музыка": "Music", "music": "Music", "видео": "Videos",
           "videos": "Videos"}

ACTIVE = ("minimize", "maximize", "restore", "snap_left", "snap_right", "close")


BROWSERS = ["chrome.exe", "msedge.exe", "firefox.exe", "browser.exe", "opera.exe", "brave.exe", "vivaldi.exe"]
# как пользователь называет программу -> имена процессов (и фрагменты заголовка), по которым окно находится
ALIASES = {
    "браузер": BROWSERS, "browser": BROWSERS, "интернет": BROWSERS,
    "хром": ["chrome.exe"], "chrome": ["chrome.exe"], "гугл хром": ["chrome.exe"],
    "эдж": ["msedge.exe"], "edge": ["msedge.exe"], "фаерфокс": ["firefox.exe"], "firefox": ["firefox.exe"],
    "яндекс": ["browser.exe"], "яндекс браузер": ["browser.exe"], "опера": ["opera.exe"], "brave": ["brave.exe"],
    "пайчарм": ["pycharm64.exe", "pycharm.exe"], "пичарм": ["pycharm64.exe", "pycharm.exe"],
    "pycharm": ["pycharm64.exe", "pycharm.exe"], "джетбрейнс": ["pycharm64.exe", "idea64.exe", "webstorm64.exe"],
    "идея": ["idea64.exe"], "intellij": ["idea64.exe"], "вебшторм": ["webstorm64.exe"],
    "вс код": ["code.exe"], "vs code": ["code.exe"], "vscode": ["code.exe"], "visual studio code": ["code.exe"],
    "код": ["code.exe"], "студия": ["devenv.exe"], "visual studio": ["devenv.exe"],
    "телеграм": ["telegram.exe"], "telegram": ["telegram.exe"], "дискорд": ["discord.exe"], "discord": ["discord.exe"],
    "стим": ["steam.exe", "steamwebhelper.exe"], "steam": ["steam.exe"], "спотифай": ["spotify.exe"],
    "spotify": ["spotify.exe"], "яндекс музыка": ["яндекс музыка", "yandexmusic.exe"],
    "проводник": ["explorer.exe"], "explorer": ["explorer.exe"], "блокнот": ["notepad.exe"], "notepad": ["notepad.exe"],
    "терминал": ["windowsterminal.exe", "cmd.exe", "powershell.exe"], "консоль": ["windowsterminal.exe", "cmd.exe"],
    "командная строка": ["cmd.exe"], "powershell": ["powershell.exe", "pwsh.exe"],
    "ворд": ["winword.exe"], "word": ["winword.exe"], "эксель": ["excel.exe"], "excel": ["excel.exe"],
    "повер поинт": ["powerpnt.exe"], "powerpoint": ["powerpnt.exe"], "обс": ["obs64.exe"], "obs": ["obs64.exe"],
    "калькулятор": ["calculatorapp.exe", "calc.exe", "калькулятор"], "ватсап": ["whatsapp.exe"],
    "whatsapp": ["whatsapp.exe"], "zoom": ["zoom.exe"], "зум": ["zoom.exe"], "тимс": ["ms-teams.exe", "teams.exe"],
    "teams": ["ms-teams.exe", "teams.exe"], "слэк": ["slack.exe"], "slack": ["slack.exe"], "нотион": ["notion.exe"],
    "обсидиан": ["obsidian.exe"], "паинт": ["mspaint.exe"], "фотошоп": ["photoshop.exe"],
}

# системные программы и разделы «Параметров»: фраза пользователя -> что запустить
SYSTEM_TOOLS = {
    "диспетчер задач": "taskmgr.exe", "taskmgr": "taskmgr.exe", "панель управления": "control.exe",
    "диспетчер устройств": "devmgmt.msc", "управление дисками": "diskmgmt.msc", "службы": "services.msc",
    "управление компьютером": "compmgmt.msc", "просмотр событий": "eventvwr.msc", "калькулятор": "calc.exe",
    "блокнот": "notepad.exe", "paint": "mspaint.exe", "паинт": "mspaint.exe", "вырезка": "ms-screenclip:",
    "ножницы": "ms-screenclip:", "командная строка": "cmd.exe", "powershell": "powershell.exe",
    "параметры": "ms-settings:", "настройки windows": "ms-settings:", "звук": "ms-settings:sound",
    "экран": "ms-settings:display", "дисплей": "ms-settings:display", "ночной свет": "ms-settings:nightlight",
    "bluetooth": "ms-settings:bluetooth", "блютуз": "ms-settings:bluetooth", "wifi": "ms-settings:network-wifi",
    "вайфай": "ms-settings:network-wifi", "wi-fi": "ms-settings:network-wifi", "сеть": "ms-settings:network",
    "интернет": "ms-settings:network", "впн": "ms-settings:network-vpn", "vpn": "ms-settings:network-vpn",
    "обновления": "ms-settings:windowsupdate", "обновление windows": "ms-settings:windowsupdate",
    "приложения": "ms-settings:appsfeatures", "программы": "ms-settings:appsfeatures",
    "автозагрузка": "ms-settings:startupapps", "автозапуск": "ms-settings:startupapps",
    "приложения по умолчанию": "ms-settings:defaultapps", "батарея": "ms-settings:batterysaver",
    "питание": "ms-settings:powersleep", "сон": "ms-settings:powersleep", "хранилище": "ms-settings:storagesense",
    "уведомления": "ms-settings:notifications", "персонализация": "ms-settings:personalization",
    "тема": "ms-settings:themes", "фон": "ms-settings:personalization-background",
    "цвета": "ms-settings:colors", "панель задач": "ms-settings:taskbar", "язык": "ms-settings:regionlanguage",
    "клавиатура": "ms-settings:typing", "мышь": "ms-settings:mousetouchpad", "принтеры": "ms-settings:printers",
    "микрофон": "ms-settings:privacy-microphone", "камера": "ms-settings:privacy-webcam",
    "конфиденциальность": "ms-settings:privacy", "о системе": "ms-settings:about", "дата и время": "ms-settings:dateandtime",
    "звук вывод": "ms-settings:sound", "запись звука": "ms-settings:sound",
}


def process_names(query):
    """Имена процессов (или фрагменты заголовка) для запроса пользователя."""
    q = norm(query)
    if q in ALIASES:
        return ALIASES[q]
    for key in sorted(ALIASES, key=len, reverse=True):
        if key in q.split() or (len(key) > 4 and key in q):
            return ALIASES[key]
    return [q]


def register(reg, backend, memory, jay_window, launch=lambda name: "", sleep=time.sleep, clock=time.monotonic):
    hidden = []

    def desktop(action="show"):
        """Сворачивает окна по одному (кроме самого Джея) и помнит их, чтобы вернуть как было."""
        if action == "restore":
            items = list(hidden)
            hidden.clear()
            for hwnd in reversed(items):
                backend.window_action(hwnd, "restore")
            jay_window("keep")
            return "Вернул окна." if items else "Нечего возвращать."
        items = [w[0] for w in backend.windows(True)]
        if not items and hidden:                          # повторное «рабочий стол»: запомненные окна не теряем
            return "Рабочий стол уже показан."
        hidden[:] = items
        for hwnd in items:
            backend.window_action(hwnd, "minimize")
        jay_window("keep")
        return "Показал рабочий стол."

    def list_windows():
        items = backend.windows()
        if not items:
            return "Открытых окон нет."
        return "; ".join(f"{title[:70]} ({proc})" for _, title, proc in items[:25])

    def find_window(query, skip=()):
        """Окна, подходящие под запрос: сначала по процессу из алиасов, потом по заголовку."""
        wanted = [norm(w) for w in process_names(query)]
        items = [w for w in backend.windows() if w[0] not in skip]
        by_proc = [w for w in items if any(x == norm(w[2]) or x == norm(w[2]).replace(".exe", "") for x in wanted)]
        if by_proc:
            return by_proc
        return [w for w in items if any(x and (x in norm(w[1]) or x in norm(w[2])) for x in wanted)]

    def window_control(query, action="focus"):
        hits = find_window(query)
        if not hits:
            return f"Окно «{query}» не нашёл. Открытые: {list_windows()}"
        if action == "close" and len(hits) > 1:
            return "Подходит несколько окон, ничего не закрыл: " + "; ".join(h[1][:50] for h in hits[:6])
        backend.window_action(hits[0][0], action)
        return f"Готово: {hits[0][1][:60]}."

    def active_window(action):
        """Действие с окном пользователя. Само окно Джея (даже закреплённое поверх) не затрагивается."""
        if action not in ACTIVE:
            return "Ошибка: action = minimize, maximize, restore, snap_left, snap_right, close."
        items = backend.windows(True)
        if not items:
            return "Нет открытых окон."
        hwnd, title = items[0][0], items[0][1]
        if action in ("minimize", "maximize", "restore", "close"):
            backend.window_action(hwnd, action)
        else:
            backend.window_action(hwnd, "focus")
            backend.hotkey("win+left" if action == "snap_left" else "win+right")
        jay_window("keep")
        return f"Готово: {title[:50]}."

    def switch_window():
        backend.hotkey("alt+tab")
        return "Переключил."

    def press_keys(combo):
        backend.hotkey(combo)
        return f"Нажал {combo}."

    def clipboard(action, text=""):
        if action == "read":
            value = backend.get_clipboard()
            return value[:8000] if value else "Буфер обмена пуст."
        if action == "write":
            backend.set_clipboard(text)
            return "Скопировал в буфер."
        return "Ошибка: action = read или write."

    def type_text(text):
        backend.set_clipboard(text)
        backend.hotkey("ctrl+v")
        return "Вставил текст в активное окно."

    def power(action, delay_seconds=30):
        if action == "lock":
            backend.lock()
            return "Заблокировал."
        if action not in ("sleep", "cancel", "shutdown", "restart"):
            return "Ошибка: action = lock, sleep, shutdown, restart, cancel."
        delay_seconds = max(5, min(3600, int(delay_seconds)))
        backend.power(action, delay_seconds)
        return {"sleep": "Перевожу в сон.", "cancel": "Отменил выключение.",
                "shutdown": f"Выключу компьютер через {delay_seconds} с.",
                "restart": f"Перезагружу через {delay_seconds} с."}[action]

    def screen(action, level=None, change=None):
        if action == "screenshot":
            backend.hotkey("win+prtsc")
            return "Сделал скриншот, он в Изображения/Снимки экрана."
        if action == "snip":
            backend.hotkey("win+shift+s")
            return "Открыл вырезку экрана."
        if action == "brightness":
            if change is not None:
                now = backend.brightness()
                if now is None:
                    return "Не удалось узнать яркость."
                return f"Яркость {backend.brightness(max(0, min(100, now + int(change))))}%."
            if level is None:
                value = backend.brightness()
                return f"Яркость {value}%." if value is not None else "Не удалось узнать яркость."
            return f"Яркость {backend.brightness(level)}%."
        if action in ("dark", "light"):
            backend.dark_mode(action == "dark")
            return "Тёмная тема включена." if action == "dark" else "Светлая тема включена."
        return "Ошибка: action = screenshot, snip, brightness, dark, light."

    def open_folder(name):
        key = FOLDERS.get(norm(name))
        home = Path(os.environ.get("USERPROFILE", str(Path.home())))
        if key:
            backend.launch(str(home / key))
            return f"Открыл папку «{name}»."
        path = Path(name).expanduser()
        if path.is_dir():
            backend.launch(str(path))
            return "Открыл папку."
        return f"Не знаю папку «{name}». Знаю: загрузки, документы, рабочий стол, картинки, музыка, видео."

    def recycle_bin():
        return "Корзина очищена." if backend.empty_recycle_bin() else "Не удалось очистить корзину."

    def mic_mute(enable):
        backend.mic_mute(enable)
        return "Микрофон системы выключен." if enable else "Микрофон системы включён."

    def window_of_jay(action):
        return jay_window(action)

    def wait_for_window(query, skip, seconds=14):
        end = clock() + seconds
        while clock() < end:
            hits = find_window(query, skip)
            if hits:
                return hits[0]
            sleep(0.5)
        return None

    def arrange_windows(apps, layout="auto", monitor=1):
        """Раскладывает окна по экрану; незапущенные программы сначала запускает."""
        apps = [a for a in (apps or []) if a]
        if not apps:
            return "Ошибка: нужен список программ."
        areas = backend.work_areas()
        if not areas:
            return "Не удалось определить экран."
        area = areas[min(max(1, int(monitor or 1)), len(areas)) - 1]
        try:
            rects = grid.cells(layout, area, len(apps))
        except ValueError as e:
            return f"Ошибка: {e}"
        placed, missing, used = [], [], set()
        for slot, query in enumerate(apps):
            if slot >= len(rects):
                missing.append(f"{query} (нет места в раскладке)")
                continue
            hit = (find_window(query, used) or [None])[0]
            if hit is None:
                launch(query)
                hit = wait_for_window(query, used)
            if hit is None:
                missing.append(query)
                continue
            used.add(hit[0])
            backend.move_window(hit[0], rects[slot])
            placed.append(hit)
        jay_window("keep")
        if not placed:
            return "Ничего не получилось: не нашёл окна " + ", ".join(missing)
        text = "Разложил: " + "; ".join(f"{w[1][:40]}" for w in placed) + "."
        return text + (" Не получилось: " + ", ".join(missing) + "." if missing else "")

    def run_steps(steps):
        """Цепочка действий подряд: focus/keys/type/open/wait. Останавливается на первой ошибке."""
        steps = [str(x).strip() for x in (steps or []) if str(x).strip()][:25]
        if not steps:
            return "Ошибка: нужен список шагов."
        done = []
        for n, step in enumerate(steps, 1):
            kind, _, arg = step.partition(":")
            kind, arg = norm(kind), arg.strip()
            if kind in ("focus", "окно", "перейти"):
                hits = find_window(arg)
                if not hits:
                    return f"Остановился на шаге {n} ({step}): окно не нашёл. Сделано: {len(done)}."
                backend.window_action(hits[0][0], "focus")
                sleep(0.45)
            elif kind in ("keys", "key", "клавиши"):
                if not arg:
                    return f"Остановился на шаге {n}: пустые клавиши."
                backend.hotkey(arg)
                sleep(0.3)
            elif kind in ("type", "text", "текст"):
                backend.set_clipboard(arg)
                backend.hotkey("ctrl+v")
                sleep(0.3)
            elif kind in ("open", "открыть"):
                if not find_window(arg):
                    launch(arg)
                    if not wait_for_window(arg, ()):
                        return f"Остановился на шаге {n} ({step}): не открылось. Сделано: {len(done)}."
                else:
                    backend.window_action(find_window(arg)[0][0], "focus")
                sleep(0.4)
            elif kind in ("wait", "ждать", "пауза"):
                try:
                    sleep(min(5.0, max(0.0, float(arg or 500) / 1000)))
                except ValueError:
                    return f"Остановился на шаге {n}: неверная пауза."
            else:
                return f"Остановился на шаге {n}: неизвестный шаг «{step}». Шаги: focus, keys, type, open, wait."
            done.append(step)
        jay_window("keep")
        return f"Выполнил {len(done)} шагов."

    def open_system_tool(name):
        key = norm(name)
        target = SYSTEM_TOOLS.get(key) or next((v for k, v in SYSTEM_TOOLS.items() if k in key or key in k), None)
        if not target:
            return "Не знаю такого раздела. Знаю: " + ", ".join(list(SYSTEM_TOOLS)[:40])
        backend.launch(target)
        return f"Открыл: {name}."

    def focus_only(query):
        """Оставляет на экране одно окно, остальные сворачивает."""
        hits = find_window(query)
        if not hits:
            return f"Окно «{query}» не нашёл."
        keep = hits[0][0]
        for hwnd, _, _ in backend.windows(True):
            if hwnd != keep:
                backend.window_action(hwnd, "minimize")
        backend.window_action(keep, "maximize")
        backend.window_action(keep, "focus")
        jay_window("keep")
        return f"Оставил только {hits[0][1][:40]}."

    def set_preference(key, value):
        return "Запомнил." if memory.set_pref(key, value) else "Не удалось запомнить."

    def forget_preference(key):
        return "Забыл." if memory.remove_pref(key) else "Такого предпочтения нет."

    def get_preferences():
        prefs = memory.prefs()
        return "; ".join(f"{k}: {v}" for k, v in prefs.items()) or "Предпочтений пока нет."

    s, i = "string", "integer"
    reg.add("show_desktop", "Свернуть все окна и показать рабочий стол (повторно — вернуть окна)", desktop,
            {"action": (s, "show или restore", False)})
    reg.add("list_windows", "Какие окна сейчас открыты", list_windows)
    reg.add("window_control", "Окно по части заголовка или имени программы: focus, minimize, maximize, restore, close",
            window_control, {"query": (s, "часть заголовка или процесса", True), "action": (s, "действие", False)})
    reg.add("active_window", "Действие с текущим активным окном: minimize, maximize, restore, snap_left, snap_right, "
            "close (для «сверни это», «закрой это окно»)", active_window, {"action": (s, "действие", True)})
    reg.add("switch_window", "Переключиться на предыдущее окно (Alt+Tab)", switch_window)
    reg.add("press_keys", "Нажать сочетание клавиш, например win+tab, ctrl+shift+esc, f11, ctrl+w", press_keys,
            {"combo": (s, "клавиши через +", True)})
    reg.add("clipboard", "Прочитать или записать буфер обмена", clipboard,
            {"action": (s, "read или write", True), "text": (s, "текст для write", False)})
    reg.add("type_text", "Напечатать (вставить) текст в активное окно", type_text, {"text": (s, "текст", True)})
    reg.add("power", "Питание: lock, sleep, shutdown, restart, cancel. Выключение и перезагрузку — только по "
            "явной просьбе", power, {"action": (s, "lock, sleep, shutdown, restart, cancel", True),
                                     "delay_seconds": (i, "задержка для shutdown/restart, по умолчанию 30", False)})
    reg.add("screen", "Экран: screenshot, snip, brightness (level 0-100), dark, light", screen,
            {"action": (s, "действие", True), "level": (i, "яркость 0-100", False), "change": (i, "на сколько изменить яркость, + или -", False)})
    reg.add("open_folder", "Открыть папку: загрузки, документы, рабочий стол, картинки, музыка, видео или путь",
            open_folder, {"name": (s, "папка", True)})
    reg.add("empty_recycle_bin", "Очистить корзину (только по явной просьбе)", recycle_bin, timeout=30)
    reg.add("mic_mute", "Выключить или включить микрофон в системе", mic_mute,
            {"enable": ("boolean", "true — выключить", True)})
    reg.add("jay_window", "Окно самого Джея: hide (спрятать в трей), expand (вернуть окно), "
            "mini (то же, что hide), on_top (поверх всех окон), not_on_top", window_of_jay, {"action": (s, "действие", True)})
    reg.add("arrange_windows", "Разложить окна по экрану: «раздели экран, слева браузер, справа PyCharm», окна рядом, "
            "в три колонки, четыре угла. apps — программы по порядку слева направо (сверху вниз); не запущенные "
            "запустятся сами. layout: auto, halves (две половины), thirds, quad, wide_left (2/3 + 1/3), "
            "wide_right (1/3 + 2/3), rows (верх/низ), full, left, right, top, bottom, center. monitor — номер "
            "монитора (1 — основной)", arrange_windows,
            {"apps": ("array", "программы по порядку", True), "layout": (s, "раскладка", False),
             "monitor": (i, "номер монитора", False)}, timeout=40)
    reg.add("run_steps", "Выполнить цепочку действий подряд за один вызов. steps — строки: «focus: Word» (перейти в окно), "
            "«keys: ctrl+c» (сочетание клавиш), «type: текст» (вставить текст), «open: программа» (открыть или "
            "перейти), «wait: 500» (пауза, мс). Для «возьми всё из Word и вставь в браузер»", run_steps,
            {"steps": ("array", "шаги по порядку", True)}, timeout=60)
    reg.add("open_system_tool", "Открыть системную программу или раздел «Параметров» Windows: диспетчер задач, "
            "звук, экран, ночной свет, Bluetooth, Wi-Fi, обновления, автозапуск, приложения по умолчанию, питание "
            "и т.д.", open_system_tool, {"name": (s, "название", True)})
    reg.add("focus_only", "Оставить на экране одно окно, остальные свернуть («оставь только браузер»)", focus_only,
            {"query": (s, "программа или часть заголовка", True)})
    reg.add("set_preference", "Запомнить предпочтение пользователя, чтобы больше не переспрашивать "
            "(например «колонки» = «Realtek Speakers», «браузер» = «Chrome», «музыка» = «Яндекс Музыка»)",
            set_preference, {"key": (s, "что именно, коротко", True), "value": (s, "выбор пользователя", True)})
    reg.add("forget_preference", "Забыть предпочтение", forget_preference, {"key": (s, "что именно", True)})
    reg.add("get_preferences", "Список запомненных предпочтений", get_preferences)
