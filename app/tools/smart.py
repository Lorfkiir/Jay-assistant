"""Инструменты: свой сервер по SSH и умный дом Xiaomi."""


def register(reg, server=None, home=None):
    s, i, b = "string", "integer", "boolean"

    def guard(fn):
        def wrapped(**kw):
            try:
                return fn(**kw)
            except RuntimeError as e:
                return str(e)
        return wrapped

    if server is not None:
        def status(what="overview", name=""):
            what = (what or "overview").lower()
            if what == "services":
                return server.services()
            if what == "service":
                return server.service(name)
            if what == "docker":
                return server.docker()
            if what == "updates":
                return server.updates()
            return server.overview()

        reg.add("server_status", "Свой Ubuntu-сервер (SSH): overview - состояние (нагрузка, память, диск, температура, упавшие сервисы), "
                "services - запущенные сервисы, service - один сервис по name, docker - контейнеры, updates - сколько обновлений пакетов. "
                "«как сервер», «что с сервером», «работает ли nginx»", guard(status),
                {"what": (s, "overview, services, service, docker, updates", False), "name": (s, "имя сервиса для service", False)}, timeout=70)
        reg.add("server_logs", "Последние строки журнала сервиса на сервере", guard(lambda name, lines=20: server.logs(name, lines)),
                {"name": (s, "имя сервиса, например nginx", True), "lines": (i, "сколько строк, до 50", False)}, timeout=30)
        reg.add("server_action", "Подготовить изменение на сервере: restart/start/stop сервиса, docker_restart контейнера (name), update или upgrade пакетов, reboot, shutdown. "
                "Ничего не выполняет: человек должен отдельно сказать «да», потом вызови server_confirm",
                guard(lambda action, name="": server.stage(str(action).lower(), name)),
                {"action": (s, "restart, start, stop, docker_restart, update, upgrade, reboot, shutdown", True), "name": (s, "имя сервиса или контейнера", False)})
        reg.add("server_confirm", "Выполнить подготовленное действие на сервере, только после «да» человека в его следующей реплике",
                guard(lambda: server.confirm()), {}, timeout=650)
        reg.add("server_cancel", "Отменить подготовленное действие на сервере", guard(lambda: server.cancel()), {})

    if home is not None:
        def act(device="", action="status", level=""):
            return home.run(device, action, level)

        reg.add("home", "Умный дом Xiaomi. Робот-пылесос: start (уборка), stop, pause, home (на станцию), find (сигнал), fan с level тихо/обычно/сильно/максимум, status. "
                "Розетка или лампа: on, off, status. «запусти пылесос», «пылесос домой», «выключи лампу», «заряд пылесоса»", act,
                {"device": (s, "название или род устройства: пылесос, лампа…; пусто, если устройство одно", False),
                 "action": (s, "start, stop, pause, home, find, fan, on, off, status", False), "level": (s, "мощность для fan", False)}, timeout=15)
