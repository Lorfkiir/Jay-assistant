"""Сборка реестра инструментов."""
import urllib.parse

from core.util import run

import card as card_mod

from . import win
from .apps import Apps, norm
from .registry import Registry
from . import code, device as devicemod, extra, files, system
from .content import ContentSearch
from .news import News
from .vision import Vision
from .web import Web
from core.scenarios import ALLOWED as scenarios_allowed


CARD_HELP = ("Показать в чате красивую карточку, когда это удобнее, чем слушать: подборка новостей, сравнение, список фактов, цифры. "
             'JSON: {"label":"Новости","greeting":"заголовок","items":[{"topic":"","title":"","text":"1-2 предложения","source":"","url":"https://"}],'
             '"facts":[{"label":"Параметр","value":"Значение"}],"rates":[{"name":"","value":"","delta":"","dir":"up|down|flat"}],'
             '"note":"короткое пояснение внизу"}. Только проверенные данные, ссылки только настоящие')


def build(config, net, memory, catalog, timers, info, end_dialog=lambda: None, backend=win,
          jay_window=lambda action: "Недоступно.", chat=lambda text: None, show_card=lambda card: None, cleaner=None,
          security=None, dictation=None, scenarios=None, proactive=None, turns=None, device=None, briefing=lambda: None, journal=None, pc=lambda: None, open_panel=lambda name: None, watching=None, tunnel=None, server=None, home=None):
    reg = Registry()
    from core.activity import Journal
    journal = journal or Journal()
    from core.watching import Watching
    watching = watching or Watching()
    if scenarios is None:
        from core.scenarios import Scenarios
        scenarios = Scenarios(config)
    apps = Apps(config, catalog, memory, backend)
    web = Web(net)
    news = News(net)

    def open_website(address, new_window=False):
        sites = {norm(k): v for k, v in (config.get("sites", {}) or {}).items()}
        url = sites.get(norm(address)) or journal.bookmark("get", address) or address.strip()
        if "://" not in url:
            if "." not in url or " " in url:
                return f"Не знаю адрес сайта «{address}». Передай домен."
            url = "https://" + url
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            return "Ошибка: открываю только http и https."
        backend.open_url(url)
        return f"Открыл {url}."

    def web_search(query, youtube=False):
        template = ("https://www.youtube.com/results?search_query={q}" if youtube
                    else config.get("search_url", "https://yandex.ru/search/?text={q}"))
        backend.open_url(template.replace("{q}", urllib.parse.quote_plus(query)))
        return "Открыл результаты поиска."

    def set_volume(level=None, change=None):
        vol = backend.endpoint_volume()
        current = round(vol.GetMasterVolumeLevelScalar() * 100)
        if level is None and change is None:
            return f"Громкость {current}%."
        target = max(0, min(100, round(level) if level is not None else current + round(change)))
        vol.SetMasterVolumeLevelScalar(target / 100, None)
        if target:
            vol.SetMute(0, None)
        return f"Громкость {target}%."

    def mute(enable):
        backend.endpoint_volume().SetMute(1 if enable else 0, None)
        return "Звук выключен." if enable else "Звук включён."

    def audio_output(name=""):
        devices = backend.output_devices()
        names = ", ".join(n for _, n in devices)
        if not name:
            return f"Устройства вывода: {names}."
        hits = [d for d in devices if norm(name) in norm(d[1])]
        if len(hits) != 1:
            return f"Уточни устройство. Есть: {names}."
        backend.set_default_output(hits[0][0])
        memory.set_pref("колонки по умолчанию", hits[0][1])
        return f"Звук переключён на {hits[0][1]}."

    def vpn(enable=None):
        if tunnel is not None and tunnel.has_subscription():          # личный VPN Джея из настроек («Сеть»)
            if enable is None:
                st = tunnel.status()
                if not st["enabled"]:
                    return "VPN Джея выключен."
                return {"ready": "VPN Джея работает: " + st["message"], "starting": "VPN Джея запускается.",
                        "error": "VPN Джея не работает: " + st["message"]}.get(st["state"], "VPN Джея: " + st["state"])
            config.set("vpn.enabled", bool(enable))
            tunnel.restart()
            if not enable:
                return "VPN Джея выключен. Джей ходит в сеть как обычно."
            tunnel.wait_ready(8)
            st = tunnel.status()
            return "VPN Джея включён: " + st["message"] if st["state"] == "ready" else "VPN Джея включается, подожди несколько секунд."
        if enable is None:
            return "Подписка VPN не добавлена: вставь ссылку во вкладке «Сеть» в настройках."
        cfg = config.get("vpn", {}) or {}
        if cfg.get("windows_connection"):
            args = ["rasdial", cfg["windows_connection"]] + ([] if enable else ["/disconnect"])
            code, out = run(args, timeout=20)
            return ("VPN включён." if enable else "VPN выключен.") if code == 0 else f"Ошибка VPN: {out[-300:]}"
        if enable and cfg.get("app_path"):
            backend.launch(cfg["app_path"])
            return "Запустил программу VPN."
        if not enable and cfg.get("process"):
            process = cfg["process"].lower()
            if process not in backend.processes():
                return "Программа VPN не запущена."
            backend.kill(process)
            return "Закрыл программу VPN."
        return "VPN не настроен: добавь подписку во вкладке «Сеть» в настройках."

    def steam_big_picture(enable=True):
        backend.launch("steam://open/bigpicture" if enable else "steam://close/bigpicture")
        return "Режим Big Picture " + ("включается." if enable else "закрывается.")

    chain = {"name": "", "rest": []}          # сценарий, ждущий ответа человека на осмотр очистки

    def _describe_rest(rest):
        names = {"cleanup_quick": "очистка", "cleanup_deep": "глубокая очистка", "security_scan": "проверка на вирусы"}
        return ", ".join(names.get(s["tool"], s["tool"]) for s in rest)

    def advance(name, steps):
        """Выполнить шаги подряд. На осмотре очистки останавливаемся: человек должен ответить «да», потом идём дальше."""
        results, queue = [], list(steps)
        while queue:
            step = queue.pop(0)
            tool, args = step.get("tool"), step.get("args", {})
            if tool not in scenarios_allowed:
                continue
            if tool in ("cleanup_quick", "cleanup_deep"):
                if cleaner is None:
                    results.append("Очистка недоступна.")
                    continue
                results.append(cleaner.scan_text("deep" if tool == "cleanup_deep" else "quick"))
                chain["name"], chain["rest"] = name, queue
                if queue:
                    results.append(f"Это шаг сценария «{name}». После ответа человека продолжу: {_describe_rest(queue)}.")
                return " ".join(results)
            if tool == "security_scan":
                results.append(security.scan() if security else "Проверка на вирусы недоступна.")
                continue
            results.append(reg.execute(tool, args))
        chain["name"], chain["rest"] = "", []
        return " ".join(results) or "В сценарии нет шагов."

    def after_cleanup(text, cancelled=False):
        """К ответу на «Чистить?» добавляем продолжение сценария, если он идёт."""
        if not chain["rest"]:
            return text
        name, rest = chain["name"], chain["rest"]
        if cancelled:
            chain["name"], chain["rest"] = "", []
            return text + f" Сценарий «{name}» остановлен."
        if cleaner is not None and cleaner.busy.locked():
            return text + f" Сценарий «{name}» продолжится, когда очистка закончится: тогда скажи «дальше»."
        chain["rest"] = []
        return text + " " + advance(name, rest)

    def scenario_next():
        if not chain["rest"]:
            return "Сейчас нет сценария, который ждёт продолжения."
        if cleaner is not None and cleaner.busy.locked():
            return "Очистка ещё идёт."
        name, rest = chain["name"], chain["rest"]
        chain["rest"] = []
        return advance(name, rest)

    def run_scenario(name):
        scenario = scenarios.get(name)
        if not scenario:
            return f"Нет сценария «{name}». Есть: {', '.join(scenarios.names()) or 'пока ни одного'}."
        return advance(scenario["name"], scenario.get("steps", []))

    def proactive_control(action, hours=None):
        if proactive is None:
            return "Подсказки недоступны."
        if action == "mute":
            proactive.mute(hours or 4)
            return f"Хорошо, молчу {hours or 4} ч."
        if action == "mute_today":
            left = 24 - proactive.now().hour
            proactive.mute(left)
            return "Хорошо, сегодня не побеспокою."
        if action == "off":
            proactive.set_enabled(False)
            return "Больше сам напоминать не буду. Включить обратно можно словами «включи подсказки»."
        if action == "on":
            proactive.set_enabled(True)
            return "Подсказки включены."
        return "Ошибка: action = mute, mute_today, off или on."

    def list_scenarios():
        items = [scenarios.describe(s) for s in scenarios.all().values()]
        if not items:
            return "Сценариев пока нет."
        return " | ".join(f"{i['name']}: " + "; ".join(i["steps"]) for i in items)

    def save_scenario(name, steps, description=""):
        try:
            saved = scenarios.save(name, steps, description)
        except ValueError as e:
            return f"Ошибка: {e}."
        return f"Сохранил сценарий «{saved}»."

    def delete_scenario(name):
        sc = scenarios.get(name)
        if not sc:
            return f"Нет сценария «{name}»."
        if not scenarios.delete(name):
            return "Этот сценарий встроенный, убрать его можно только в config.yaml."
        return "Удалил."

    def remember_fact(fact):
        return "Запомнил." if memory.add_fact(fact) else "Это уже записано."

    def forget_fact(text):
        hits = [f for f in memory.facts() if norm(text) and norm(text) in norm(f["text"])]
        if len(hits) != 1:
            return "Не нашёл ровно один такой факт, ничего не удалил."
        memory.remove_fact(hits[0]["id"])
        return "Удалил."

    def get_summary():
        top = ", ".join(f"{n} ({c})" for n, c in memory.top(8)) or "пока пусто"
        facts = "; ".join(f["text"] for f in memory.facts()) or "пока нет"
        items = catalog.all()
        games = ", ".join(i["name"] for i in items if i["source"] in ("steam", "epic"))[:900] or "не найдены"
        return f"Установлено программ: {len(items)}. Игры: {games}. Чаще всего запускается: {top}. Факты: {facts}."

    def finish():
        end_dialog()
        return "Диалог завершён."

    def show_card_tool(card):
        data = card_mod.from_json(card)
        if not data:
            return "Ошибка: карточка не показана: нужен JSON с хотя бы одним из полей items, facts, rates, forecast или weather."
        show_card(data)
        return "Карточка показана в чате. Голосом скажи только суть, одну-две фразы."

    s, b, i, n = "string", "boolean", "integer", "number"
    reg.add("open_app", "Открыть приложение или игру на компьютере", apps.open, {"name": (s, "название", True)})
    reg.add("close_app", "Закрыть приложение (только точное название)", apps.close, {"name": (s, "название", True)})
    reg.add("open_website", "Открыть сайт в браузере", open_website, {"address": (s, "домен, URL или название", True)})
    reg.add("web_search", "Только ОТКРЫТЬ страницу поиска в браузере или на YouTube, когда человек просит показать результаты самому. "
            "Чтобы узнать ответ, используй search_internet", web_search,
            {"query": (s, "запрос", True), "youtube": (b, "искать на YouTube", False)})
    reg.add("search_internet", "Найти в интернете свежую информацию и вернуть найденное (новости, факты, цены, "
            "события, всё, чего ты можешь не знать). Результат читай сам и отвечай своими словами", web.search,
            {"query": (s, "поисковый запрос", True)}, timeout=22)
    reg.add("get_news", "Свежие новости из крупных независимых изданий (мировые, технологии, наука, игры, спорт; на русском тоже). "
            "ВСЕГДА используй это для новостей вместо search_internet. "
            "Слова query давай по-английски и по-русски через запятую (издания англоязычные), например «chip, nvidia, чип»",
            news.get, {"category": (s, "top, world, tech, science, business, sport, games, culture, health", False),
                       "query": (s, "слова через запятую (по-английски и по-русски); пусто - все темы категории", False),
                       "lang": (s, "en, ru или all", False)}, timeout=25)
    reg.add("read_webpage", "Открыть страницу по адресу и вернуть её текст (после search_internet, "
            "если сниппетов мало)", web.read, {"url": (s, "полный адрес http/https", True)}, timeout=22)
    reg.add("set_volume", "Узнать или изменить громкость", set_volume,
            {"level": (i, "новое значение 0-100", False), "change": (i, "изменение, например -10", False)})
    reg.add("mute", "Выключить или включить звук", mute, {"enable": (b, "true - выключить звук", True)})
    reg.add("audio_output", "Список или смена устройства вывода звука", audio_output,
            {"name": (s, "часть названия устройства; пусто - список", False)})
    reg.add("vpn", "Личный VPN Джея (подписка из настроек): включить, выключить или узнать состояние («включи VPN», «выключи впн», «работает ли VPN»)", vpn,
            {"enable": (b, "true - включить, false - выключить; не указывать - только состояние", False)}, timeout=22)
    reg.add("steam_big_picture", "Steam Big Picture", steam_big_picture, {"enable": (b, "true - включить", False)})
    reg.add("run_scenario", "Запустить сценарий по имени (набор шагов: режим кино, работа, приставка). Список - list_scenarios",
            run_scenario, {"name": (s, "сценарий", True)}, timeout=200)
    reg.add("proactive_control", "Когда пользователь просит не напоминать/не подсказывать сам (батарея, диск, привычки, вечерний итог): "
            "mute - помолчать hours часов, mute_today - до завтра, off - совсем, on - включить обратно",
            proactive_control, {"action": (s, "mute, mute_today, off, on", True), "hours": (n, "сколько часов молчать", False)})
    reg.add("scenario_next", "Продолжить сценарий после очистки, когда человек сказал «дальше» или очистка закончилась", scenario_next, timeout=70)
    reg.add("list_scenarios", "Какие есть сценарии и из каких шагов они состоят", list_scenarios)
    reg.add("save_scenario", "Запомнить сценарий, когда пользователь просит: «запомни режим кино: выключи звук, открой плеер». "
            "Шаги - строки «инструмент {JSON-аргументы}», например «open_app {\"name\":\"Steam\"}», «set_volume {\"level\":30}», «show_desktop». "
            "Допустимы только: " + ", ".join(scenarios_allowed) + ". Очистку записывай шагами cleanup_quick, cleanup_deep, проверку на вирусы security_scan", save_scenario,
            {"name": (s, "короткое имя", True), "steps": ("array", "шаги", True), "description": (s, "пояснение", False)})
    reg.add("delete_scenario", "Удалить свой сценарий", delete_scenario, {"name": (s, "сценарий", True)})
    reg.add("set_timer", "Поставить таймер или напоминание", timers.add,
            {"minutes": (n, "через сколько минут (дробное)", True), "text": (s, "о чём напомнить", False)})
    reg.add("list_timers", "Список таймеров", timers.list)
    reg.add("cancel_timer", "Отменить таймер", timers.cancel, {"timer_id": (s, "id из list_timers; пусто - отменить ВСЕ (если таймеров несколько, сначала list_timers)", False)})
    reg.add("get_weather", "Погода", info.weather,
            {"city": (s, "город; пусто - где пользователь", False), "days": (i, "дней прогноза 1-7", False)}, timeout=18)
    reg.add("get_rates", "Курсы валют ЦБ РФ (по умолчанию доллар, евро, юань). Показывает карточку; голосом назови главное",
            info.rates, {"codes": (s, "коды через запятую: USD,EUR,CNY,GBP,TRY,KZT; пусто - основные", False)}, timeout=15)
    reg.add("get_crypto", "Курс криптовалют в долларах: биткоин, эфириум, TON, SOL и др. Показывает карточку с графиками за неделю; голосом назови главное",
            info.crypto, {"coins": (s, "тикеры через запятую: BTC,ETH,TON,SOL,BNB,XRP,DOGE,LTC,TRX,USDT; пусто - BTC, ETH, TON, SOL", False)}, timeout=18)
    if cleaner:
        reg.add("scan_cleanup", "Осмотреть систему перед очисткой от мусора. Ничего не удаляет, показывает карточку. "
                "mode=quick: «очисти компьютер», «почисти мусор»; mode=deep: «глубокая очистка», «очисти полностью»", cleaner.scan_text,
                {"mode": (s, "quick или deep", False)}, timeout=65)
        reg.add("cleanup_confirm", "Выполнить очистку после осмотра. Только после явного согласия человека («да», «чисти», «давай»). "
                "Без аргументов: удаляет только безопасное, выбранное в карточке", lambda: after_cleanup(cleaner.confirm_text()), timeout=120)
        reg.add("cleanup_cancel", "Отменить очистку («нет», «не надо», «отмена»)", lambda: after_cleanup(cleaner.cancel_text(), True))
    if security:
        reg.add("scan_security", "Глубокая проверка компьютера на вирусы, майнеры и подозрительные программы: процессы (подпись, путь, "
                "нагрузка, соединения), автозапуск, задачи, службы, файл hosts, состояние Защитника Windows. Только чтение, показывает карточку. "
                "Занимает около минуты. «Проверь компьютер на вирусы», «нет ли майнера», «что-то подозрительное»", security.scan, timeout=170)
        reg.add("security_inspect", "Подробности об одном процессе: файл, издатель, подпись, кто запустил, соединения, хеш SHA256. "
                "Для «что за процесс X», «это безопасно?». Потом при желании ищи имя через search_internet", security.inspect,
                {"target": (s, "PID или имя процесса, например svchost.exe", True)}, timeout=60)
        reg.add("security_verify", "Проверить файл подозрительного процесса из последней проверки движком Защитника Windows (базы и облако "
                "Microsoft). Ничего не удаляет", security.verify, {"pid": (i, "PID из находок scan_security", True)}, timeout=140)
        reg.add("security_stop", "Завершить один подозрительный процесс из последней проверки. Только после явного согласия человека "
                "(«да, заверши»). Файл не удаляет", security.stop, {"pid": (i, "PID из находок scan_security", True)}, timeout=25)
        reg.add("defender_scan", "Проверка Защитником Windows В ФОНЕ с карточкой, временем и кнопкой «Остановить»; возвращается сразу. "
                "kind=files (по умолчанию): только подозрительные файлы из последней проверки, минуты, ничего не удаляет. "
                "quick (5–20 мин) и full (часы, грузит диск) — только если человек сам просит и согласился после предупреждения: "
                "тогда confirmed=true. Не запускай full по своей инициативе", security.defender_scan,
                {"kind": (s, "files, quick или full", False), "confirmed": (b, "человек согласился после предупреждения", False)}, timeout=20)
        reg.add("defender_status", "Что сейчас с проверкой Защитником: идёт ли, сколько прошло, чем кончилась", security.defender_status)
        reg.add("defender_stop", "Остановить идущую проверку Защитником («стоп», «хватит проверять», «отмени проверку»)", security.defender_stop, timeout=20)
        reg.add("defender_quarantine", "Поместить в карантин угрозы, найденные точечной проверкой. Только после явного «да» на отдельный вопрос; "
                "файлы не стираются, их можно вернуть в Журнале защиты Windows", security.defender_quarantine, timeout=20)
    reg.add("show_card", CARD_HELP, show_card_tool, {"card": (s, "JSON карточки", True)})
    reg.add("look_at_screen", "Сделать снимок экрана и посмотреть на него. Только когда человек сам просит: «посмотри на экран», «что это за ошибка», "
            "«переведи это», «ответь на это письмо», «объясни этот график». Снимок уходит в нейросеть только на один ответ",
            Vision(reg.attach_image).look, {"question": (s, "что именно человек хочет узнать про экран", False)}, timeout=20)
    if dictation:
        reg.add("dictation", "Режим диктовки: всё, что человек говорит без слова «Джей», печатается в активное окно. "
                "«Джей, включи диктовку», «закончи диктовку»", dictation.tool, {"action": (s, "on или off", True)})
    reg.add("network_status", "Проверить интернет", info.network, timeout=15)
    reg.add("busy_processes", "Что нагружает компьютер: топ процессов по процессору и памяти («что тормозит», «почему шумит вентилятор»). "
            "Закрывать программы без просьбы нельзя: сначала назови, потом предложи close_app", info.busy, timeout=25)
    reg.add("system_info", "Время, память, диск, батарея", info.system)

    def pc_report(part="all", show=True):
        info = pc()
        if info is None:
            return "Данные о компьютере недоступны."
        if show:
            open_panel("pc")
        return info.report(part)

    reg.add("pc_report", "Рассказать про компьютер и открыть окно «Мой компьютер»: загрузка сейчас, характеристики, советы, статистика пользования. "
            "«Покажи мой пк», «как загружен компьютер», «что у меня за железо», «сколько я сижу за компьютером», «чем я больше всего пользуюсь». "
            "part: all, load, specs, advice, stats", pc_report,
            {"part": (s, "all, load, specs, advice, stats", False)}, timeout=20)

    def show_briefing():
        b = briefing()
        if b is None:
            return "Сводка недоступна."
        if b.now_manual():
            return "Собираю сводку, она появится в чате."
        return "Сейчас занят, попробуй через минуту. " + b.status()

    reg.add("show_briefing", "Показать сводку сейчас (курс, погода, новости). «Сводка», «что нового», «покажи сводку», «почему нет сводки»",
            show_briefing, timeout=15)

    def health_check():
        """Одним вызовом: как себя чувствует компьютер (ресурсы, нагрузка, автозагрузка, схема питания)."""
        parts = [info.system()]
        try:
            parts.append(info.busy())
        except Exception:
            pass
        return " ".join(p for p in parts if p)             # диск уже входит в info.system()

    reg.add("health_check", "Общее состояние компьютера: память, диск, батарея и что больше всего нагружает. «Как там мой комп», «почему тормозит», «проверь систему»",
            health_check, timeout=40)
    reg.add("get_summary", "Что я помню о человеке: его программы, частые запуски, факты (это не новости и не утренняя сводка — для неё show_briefing)", get_summary)
    reg.add("remember_fact", "Сохранить факт о пользователе", remember_fact, {"fact": (s, "короткий факт", True)})
    reg.add("forget_fact", "Удалить факт о пользователе", forget_fact, {"text": (s, "часть текста факта", True)})
    system.register(reg, backend, memory, jay_window, launch=apps.open)
    music_hooks = {}
    extra.register(reg, backend, memory, apps, config, hooks=music_hooks)
    if device is not None:
        devicemod.register(reg, device)
        controls = devicemod.Controls(hotkey=backend.hotkey)
        devicemod.register_controls(reg, controls)

    def watch(name, kw, result):
        """Журнал действий: только удачные команды, своими словами."""
        if result.startswith(("Ошибка", "Не нашёл", "Не знаю", "Не удалось", "Не ")):
            return
        text, url = "", ""
        if name == "open_app":
            text = f"открыл {kw.get('name', '')}"
        elif name == "close_app":
            text = f"закрыл {kw.get('name', '')}"
        elif name == "open_website":
            url = result.replace("Открыл ", "").rstrip(".").strip()
            text = f"открыл сайт {url}"
        elif name == "web_search":
            text = f"искал «{kw.get('query', '')}»" + (" на YouTube" if kw.get("youtube") else "")
        elif name == "play_music":
            text = "включил музыку"
        elif name in ("open_file", "set_timer", "set_reminder", "files_confirm", "send_file_to_chat"):
            text = result.rstrip(".")
        elif name == "run_scenario":
            text = f"запустил режим «{kw.get('name', '')}»"
        if text:
            journal.add(text, url if url.startswith("http") else "")
        if name == "open_website" and url.startswith("http") and config.get("stats.track", True):
            watching.note_opened(url)

    reg.observers.append(watch)
    reg.add("recall_activity", "Что пользователь делал с Джеем: открытые программы, сайты, файлы, поиски. «Что я делал вчера», «какой сайт я открывал утром», "
            "«что я искал на этой неделе». when: today, yesterday, week, any; query — слово для фильтра", journal.recall,
            {"when": (s, "today, yesterday, week, any", False), "query": (s, "слово для фильтра", False)})
    from . import comfort

    clock, lists = comfort.Clock(), comfort.Lists()
    reg.add("clock", "Время и дата: «который час», «какое сегодня число», «какой день недели». part: time, date, weekday, all", clock.say,
            {"part": (s, "time, date, weekday, all", False)})
    reg.add("days_until", "Сколько дней до даты: «сколько до Нового года» (date 2027-01-01)", clock.until, {"date": (s, "2027-01-01 или 01.01.2027", True)})
    reg.add("random_pick", "Случайность: coin («подбрось монетку»), dice («брось кубик»), number («число от 1 до 100», low/high)", comfort.random_pick,
            {"kind": (s, "coin, dice, number", False), "low": (i, "от", False), "high": (i, "до", False)})
    reg.add("lists", "Списки: «добавь в список покупок молоко и хлеб» (add), «что в списке покупок» (show), «вычеркни молоко» (remove), «очисти список» "
            "(clear), «какие у меня списки» (all). list — название: покупки, дела и любое своё", lists.run,
            {"action": (s, "add, show, remove, clear, all", True), "list": (s, "название списка", False), "item": (s, "что добавить или вычеркнуть", False)})
    awake = comfort.Awake(backend, notify=chat)
    reg.add("keep_awake", "Не давать компьютеру и экрану засыпать: on (minutes — на сколько, 0 — пока не отменят), off, status. «Не давай компьютеру уснуть "
            "на два часа», «отбой»", awake.run, {"action": (s, "on, off, status", False), "minutes": (i, "минут, 0 — без срока", False)})
    reg.add("display_off", "Погасить экран, не усыпляя компьютер: «выключи экран», «погаси монитор»", lambda: (backend.display_off(), "Погасил экран.")[1])
    reg.add("scroll", "Прокрутка под курсором: «прокрути вниз/вверх» (amount — на сколько, по умолчанию 5), «в начало», «в конец» (top, bottom)",
            lambda direction="down", amount=5: comfort.scroll(backend, direction, amount),
            {"direction": (s, "down, up, top, bottom", False), "amount": (i, "сколько прокрутить", False)})
    appvol = comfort.AppVolume(backend, apps)
    reg.add("app_volume", "Громкость одной программы: «сделай хром потише» (change -20), «в дискорде на 30» (level), «выключи звук в браузере» (mute true), "
            "«верни звук» (mute false)", appvol.run, {"app": (s, "программа", True), "level": (i, "0-100", False),
                                                         "change": (i, "на сколько изменить, ±", False), "mute": ("boolean", "true — без звука", False)})
    if device is not None:
        focus = comfort.Focus(controls, chat)
        reg.add("focus_session", "Сеанс фокуса (помодоро): уведомления выключены на N минут (по умолчанию 25), потом вернутся. action stop — досрочно. "
                "«Включи фокус на 40 минут»", focus.run, {"minutes": (i, "минут", False), "action": (s, "start или stop", False)})
    reg.add("wifi", "Wi-Fi: list (сохранённые сети), connect (к сохранённой), disconnect. «Подключись к домашнему вайфаю»", comfort.wifi,
            {"action": (s, "list, connect, disconnect", False), "name": (s, "сеть", False)}, timeout=30)
    updates = comfort.AppUpdates(notify=chat)
    reg.add("app_updates", "Обновления программ через winget: list (что можно обновить) или install («обнови все программы», только по просьбе)",
            updates.run, {"action": (s, "list или install", False)}, timeout=90)

    from .yamusic import LIKED_NAMES, YandexMusic

    def liked_url():
        for name in LIKED_NAMES:
            hit = journal.marks.get(name)                   # только точное имя: «любимое кино» — не плейлист
            if hit and "music.yandex" in hit:
                return hit
        return str(config.get("music.liked_url", "") or "")

    from core.util import powershell as _ps
    yamusic = YandexMusic(backend.open_url, _ps, lambda: backend.press(0xB3), saved_url=liked_url)
    music_hooks["yandex"] = yamusic.run
    reg.add("yandex_music", "Яндекс Музыка в браузере: wave — открыть сайт и включить «Мою волну» («включи Яндекс Музыку», «открой Яндекс Музыку», "
            "«включи мою волну»); liked — включить «Мне нравится» («включи понравившуюся музыку», «включи что мне понравилось», «моя музыка»); "
            "open — только открыть", yamusic.run, {"what": (s, "wave, liked, open", False)}, timeout=100)

    from .powerplan import PowerPlan
    from .tabs import Tabs

    plan = PowerPlan(backend, apps, notify=chat)
    reg.add("power", "Питание: shutdown, restart, sleep, lock, signout, hibernate, cancel (отменить), status. Выполняется СРАЗУ и без переспроса, когда человек "
            "просит: «выключи компьютер», «усыпи». Отложить: minutes («выключи через 30 минут») или after=программа («выключи, когда закроется "
            "Steam / плеер / загрузчик»)", plan.run,
            {"action": (s, "shutdown, restart, sleep, lock, signout, hibernate, cancel, status", True),
             "minutes": (n, "через сколько минут (0 — сразу)", False), "after": (s, "дождаться закрытия этой программы", False),
             "delay_seconds": (i, "задержка в секундах, обычно не нужна", False)}, timeout=15)
    tabs = Tabs(backend.hotkey, foreground=lambda handle: backend.window_action(handle, "focus") if hasattr(backend, "window_action") else None,
                foreground_process=getattr(backend, "foreground_process", lambda: ""))
    watching.bind(tabs, chat)
    reg.add("continue_watching", "Продолжить фильм, сериал или видео, которое человек смотрел в браузере: «продолжи фильм», «досмотри сериал», «включи, "
            "что я смотрел». Открывает последнюю страницу видеосайта (место просмотра помнит сам сайт; для YouTube/RuTube Джей добавляет время). "
            "what: film (по умолчанию, сначала киносайты), video (любое видео), show (что смотрел), clear (забыть); query — часть названия",
            lambda what="film", query="": watching.run(backend.open_url, what, query),
            {"what": (s, "film, video, show, clear", False), "query": (s, "часть названия фильма", False)})
    def bookmark(action, name="", url=""):
        if action == "save" and not url:
            url = tabs.url() or ""                         # адрес открытой страницы; иначе — то, что Джей открывал последним
        return journal.bookmark(action, name, url)

    reg.add("bookmark", "Закладки по голосу: save (запомнить ТЕКУЩУЮ страницу браузера под именем), list, delete. Открыть закладку — open_website "
            "с её названием", bookmark, {"action": (s, "save, list, delete", True), "name": (s, "название закладки", False),
                                          "url": (s, "адрес, если назвали", False)}, timeout=25)
    reg.add("browser_tabs", "Вкладки браузера: list (какие открыты), close_current, close_matching (закрыть вкладки, в названии которых есть text: "
            "«закрой вкладки с ютубом»), close_others (оставить только текущую), close_all (закрыть браузер со всеми вкладками). "
            "Без подтверждения: человек просит прямо", tabs.run,
            {"action": (s, "list, close_current, close_matching, close_others, close_all", True),
             "text": (s, "часть названия вкладки или сайта для close_matching", False), "browser": (s, "хром, эдж, яндекс, firefox; пусто — тот, где человек сейчас", False)}, timeout=90)
    if hasattr(timers, "add_at"):
        reg.add("set_reminder", "Напоминание на время суток или дату: when «22:00» или «2026-12-25 09:30», repeat — daily/weekdays/weekly для повторов "
                "(«каждый день в 22:00 напомни про таблетки»). Для «через N минут» используй set_timer", timers.add_at,
                {"when": (s, "время 22:00 или дата и время 2026-12-25 09:30", True), "text": (s, "о чём напомнить", True),
                 "repeat": (s, "daily, weekdays, weekly или пусто", False)})
    from . import smart
    smart.register(reg, server, home)
    files.register(reg, backend, chat, turns=turns)
    code.register(reg, backend, config, chat, turns=turns)
    files_obj = reg.tools.get("open_file")
    if files_obj and hasattr(files_obj.fn, "__self__"):
        search = ContentSearch(files_obj.fn.__self__)
        reg.add("search_in_files", "Найти документ по СОДЕРЖИМОМУ (слова из текста внутри txt, docx, xlsx, pptx, pdf), а не по названию: "
                "«найди договор, где была сумма 40 тысяч», «в каком файле я писал про отпуск». Только личные папки",
                search.search, {"query": (s, "слова из текста документа", True), "folder": (s, "документы (по умолчанию), загрузки, рабочий стол", False)}, timeout=40)
        reg.add("open_found", "Открыть файл, найденный через search_in_files (путь из результата). Программы и скрипты не открывает",
                search.open_found, {"path": (s, "полный путь из результата поиска", True)})
    reg.add("end_dialog", "Завершить разговор (спасибо, отбой, хватит)", finish)
    return reg
