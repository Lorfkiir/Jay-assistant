"""Какие инструменты показывать нейросети в этой реплике. Все ~100 описаний — это 30 тысяч знаков на каждый запрос: дольше ответ
и больше шансов выбрать не тот инструмент. Поэтому: основной набор всегда + группы, чьи слова встретились в реплике
(+ группы инструментов, которыми пользовались только что: «да» после плана файлов). Если реплика не похожа ни на одну тему — отдаём всё."""
import re

CORE = ("open_app", "close_app", "open_website", "web_search", "search_internet", "read_webpage", "get_news", "get_weather", "get_rates", "get_crypto",
        "set_volume", "mute", "media_key", "play_music", "now_playing", "set_timer", "remember_fact", "forget_fact", "end_dialog", "clock", "calculate",
        "press_keys", "show_card", "look_at_screen", "jay_window", "power", "window_control", "show_desktop", "active_window", "yandex_music",
        "continue_watching", "run_scenario", "list_scenarios", "get_summary", "keep_awake", "display_off", "lists", "set_reminder", "browser_tabs",
        "clipboard", "add_note")

GROUPS = {
    "files": (r"файл|папк|документ|скачан|загрузк|перенес|перемест|скопиру|скопируй|удали|разлож|отсортир|pdf|проводник|корзин|архив|фотк|фото |картинк",
              ("files_find", "open_file", "files_plan", "files_sort", "files_confirm", "files_cancel", "send_file_to_chat", "open_folder", "find_file",
               "search_in_files", "open_found", "empty_recycle_bin", "bookmark")),
    "cleanup": (r"очист|мусор|кэш|корзин|освободи|место на диск|забит",
                ("scan_cleanup", "cleanup_confirm", "cleanup_cancel", "empty_recycle_bin", "disk_space", "startup_apps")),
    "pc": (r"компьютер|комп\b|пк\b|ноутбук|процессор|видеокарт|памят|оператив|диск|нагрузк|тормоз|завис|статистик|характеристик|температур|батаре|заряд|"
           r"сеть|интернет|вай.?фай|wi.?fi|bluetooth|блютуз|vpn|впн|скорост|обнови|автозапуск|что (?:ест|грузит)|сводк",
           ("system_info", "busy_processes", "pc_report", "health_check", "network_status", "wifi", "radio", "vpn", "startup_apps", "disk_space",
            "device_about", "app_updates", "notifications", "show_briefing", "open_system_tool", "power_plan")),
    "security": (r"безопасн|вирус|защит|угроз|антивирус|defender|подозрит|взлом|скан|троян|майнер",
                 ("scan_security", "security_inspect", "security_verify", "security_stop", "defender_scan", "defender_status", "defender_stop",
                  "defender_quarantine", "busy_processes")),
    "windows": (r"окн|сверни|разверни|раскладк|слева|справа|монитор|рабочий стол|вкладк|переключ|закрепи|экран|яркост|скриншот|тёмн|темн|ночн|"
                r"полный экран|микрофон|наушник|колонк|вывод звук|прокрути|крути|вниз|вверх|рабочие столы",
                ("list_windows", "switch_window", "arrange_windows", "focus_only", "virtual_desktop", "screen", "display_off", "shortcut", "open_system_tool",
                 "browser_tabs", "scroll", "mic_mute", "audio_output", "app_volume", "steam_big_picture", "keep_awake", "power_plan")),
    "text": (r"перепиш|исправ|переведи|перевод|перескажи|выдел|буфер|текст|напиши|набери|продиктуй|письм|ответь|вежлив|короче|вставь|диктов|прочитай|о чём",
             ("selection_read", "selection_replace", "clipboard", "type_text", "dictation", "read_webpage")),
    "notes": (r"заметк|запиши|напомни|напоминан|список|покупк|будильник|таймер|через .{0,12}(?:минут|час|секунд)|календар|дел[ао]|каждый день|завтра в",
              ("add_note", "read_notes", "set_reminder", "set_timer", "list_timers", "cancel_timer", "lists", "days_until", "focus_session")),
    "modes": (r"режим|сценари|игров|ночной|рабочий|фокус|не беспокоить|уведомлен|подготовь|настрой",
              ("run_scenario", "list_scenarios", "save_scenario", "delete_scenario", "scenario_next", "proactive_control", "notifications",
               "focus_session", "run_steps", "keep_awake", "power_plan")),
    "memory": (r"запомни|забудь|предпочт|настройк|что ты (?:знаешь|помнишь)|обращай|называй",
               ("remember_fact", "forget_fact", "set_preference", "forget_preference", "get_preferences", "proactive_control")),
    "journal": (r"вчера|что я делал|закладк|эту страницу|истори|что я смотрел|продолж|досмотр|сегодня утром|на прошлой",
                ("recall_activity", "bookmark", "continue_watching", "browser_tabs")),
    "code": (r"код|функци|\.(?:py|js|ts|cs|java|cpp)\b|\bide\b|pycharm|vscode|тест|баг|ошибк|\bgit\b|класс|строк|рефактор|скрипт",
             ("ide_context", "code_list", "code_read", "code_search", "code_edit", "code_apply", "code_cancel", "code_undo", "ide_open", "code_run",
              "code_test", "selection_read", "search_in_files")),
    "random": (r"монет|кубик|случайн|рандом|выбери|орёл|орел|реш[кт]",
               ("random_pick",)),
    "music": (r"музык|песн|трек|радио|плейлист|волн|яндекс|плеер|альбом|исполнител|громкост",
              ("radio", "app_volume", "audio_output", "now_playing")),
    "server": (r"сервер|ubuntu|убунт|linux|линукс|docker|докер|контейнер|nginx|сервис|аптайм|journal|журнал сервис|vps|хостинг",
               ("server_status", "server_logs", "server_action", "server_confirm", "server_cancel")),
    "home": (r"пылесос|уборк|робот|умный дом|умного дома|розетк|ламп|лампочк|свет\b|торшер|xiaomi|mi home|ксиаоми|сяоми",
             ("home",)),
    "game": (r"игр|стим|steam|big picture", ("steam_big_picture", "open_app", "arrange_windows")),
}
_COMPILED = {k: (re.compile(rx, re.I), names) for k, (rx, names) in GROUPS.items()}
_BY_TOOL = {}
for _k, (_rx, _names) in _COMPILED.items():
    for _n in _names:
        _BY_TOOL.setdefault(_n, set()).add(_k)


def select(available, text, recent=()):
    """Имена инструментов для этой реплики или None («показать все»). available — что вообще есть; recent — инструменты последних реплик."""
    text = " ".join(str(text or "").lower().split())
    groups = {k for k, (rx, _) in _COMPILED.items() if rx.search(text)}
    for name in recent:
        groups |= _BY_TOOL.get(name, set())
    if not groups and not (len(text.split()) <= 2 and recent):
        return None
    names = set(CORE) | set(recent)
    for k in groups:
        names |= set(_COMPILED[k][1])
    return [n for n in available if n in names]
