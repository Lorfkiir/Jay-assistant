"""Методы, доступные JS через window.pywebview.api. Атрибуты с «_» pywebview не публикует."""
import logging
import time
import threading
from pathlib import Path

from providers.base import human_error
from providers.catalog import SERVICES, STT_PROVIDERS
from providers.stt import resolve_provider
from voice import mic, piper, spotter
from voice.gemini_tts import VOICES as GEMINI_VOICES
from voice.edge import VOICES as EDGE_VOICES
from voice import silero
from voice.silero import SPEAKERS as SILERO_VOICES

log = logging.getLogger("api")

FIELDS = ("provider", "model", "proxy", "stt_provider", "city", "user_name")


def _version():
    try:
        return (Path(__file__).parent / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class Api:

    def __init__(self, app):
        self._app = app

    @staticmethod
    def _safe(fn, default):
        """Сбой второстепенной части (нет звуковых устройств, битый гардероб) не должен ронять окно настроек."""
        try:
            return fn()
        except Exception:
            log.exception("настройки: %s", getattr(fn, "__name__", fn))
            return default

    def ready(self):
        self._app.bridge.ready()
        return True

    def get_settings(self):
        c, keys = self._app.config, self._app.keys
        data = {f: c.get(f, "") for f in FIELDS}
        try:
            resolve_provider(c)
            note = ""
        except Exception as e:
            note = str(e)
        data.update({
            "autostart": bool(c.get("autostart")),
            "input_device": c.get("voice.input_device", ""),
            "sensitivity": c.get("voice.sensitivity", 50),
            "briefing": {"enabled": bool(c.get("briefing.enabled", True)), "speak": bool(c.get("briefing.speak", True)),
                         "crypto": bool(c.get("briefing.crypto", True)), "time": c.get("briefing.time", "00:00"), "news_hours": int(c.get("briefing.news_hours", 0) or 0),
                         "status": self._safe(lambda: self._app.briefing.status(), "")},
            "stats": {"track": bool(c.get("stats.track", True))},
            "proactive": {"enabled": bool(c.get("proactive.enabled", True)), "battery": bool(c.get("proactive.battery", True)),
                          "disk": bool(c.get("proactive.disk", True)), "habits": bool(c.get("proactive.habits", True)),
                          "evening": str(c.get("proactive.evening", "") or "")},
            "local_wake": bool(c.get("voice.local_wake", True)),
            "local_model": bool(self._safe(spotter.installed, False)) and bool(self._safe(spotter.package_available, False)),
            "voice_interrupt": bool(c.get("voice.barge_in", True)),
            "hotkey": c.get("voice.hotkey", "ctrl+alt+j") or "",
            "voice_ready": bool(self._safe(piper.installed, [])),
            "turbo": bool(c.get("turbo", False)),
            "tts_rate": c.get("voice.tts_rate", "+8%"),
            "tts_engine": c.get("voice.tts_engine", "edge"),
            "silero_voice": c.get("voice.silero_voice", "eugeny") or "eugeny",
            "silero_voices": [{"id": i, "title": t} for i, t in SILERO_VOICES],
            "silero_ready": bool(self._safe(silero.ready, False)),
            "edge_voice": c.get("voice.edge_voice", "ru-RU-DmitryNeural") or "ru-RU-DmitryNeural",
            "edge_voices": [{"id": i, "title": t} for i, t in EDGE_VOICES],
            "gemini_voice": c.get("voice.gemini_voice", "Charon") or "Charon",
            "gemini_voices": [{"id": i, "title": t} for i, t in GEMINI_VOICES],
            "gemini_ready": bool(keys.get("gemini")),
            "on_top": bool(c.get("on_top")),
            "devices": self._safe(mic.devices, []),
            "services": [{"id": s.id, "title": s.title, "hint": s.hint, "has_key": bool(keys.get(s.id)),
                          "model": s.models[0] if s.models else "", "stt": bool(s.stt), "chat": s.chat} for s in SERVICES.values()],
            "stt_providers": list(STT_PROVIDERS),
            "stt_note": note,
            "vpn": self._app.tunnel.status(),
            "version": _version(),
        })
        return data

    def health(self):
        """Что у Джея не так, простым языком: [{id, title, status ok|warn|bad, text, fix}]. fix — что нажать (key, voice, hotkey, mic)."""
        a = self._app
        rows = []

        def add(id, title, status, text, fix=""):
            rows.append({"id": id, "title": title, "status": status, "text": text, "fix": fix})
        try:
            service = SERVICES.get(a.config.get("provider", "gemini")) or SERVICES["gemini"]
            has_key = bool(a.keys.get(service.id))
            if not has_key and a.keys.unreadable(service.id):
                add("key", "Нейросеть", "bad", f"Ключ {service.title} не читается: он сохранён на другом компьютере или под другим пользователем Windows. Введи его заново", "key")
            else:
                add("key", "Нейросеть", "ok" if has_key else "bad", f"{service.title}: ключ сохранён" if has_key else f"Нет ключа для {service.title}. Без него Джей не отвечает",
                    "" if has_key else "key")
        except Exception as e:
            add("key", "Нейросеть", "bad", str(e)[:140], "key")
        mic_ = a.mic_status
        add("mic", "Микрофон", "ok" if mic_.get("ok") else "bad", mic_.get("text") or ("Слышу" if mic_.get("ok") else "Микрофон недоступен"), "" if mic_.get("ok") else "mic")
        ready = bool(self._safe(piper.installed, []))
        engine = a.config.get("voice.tts_engine", "edge")
        if engine == "silero":
            if silero.ready():
                add("voice", "Голос", "ok", "Silero (на компьютере)" if not a.voice._silero().failed else "Silero не запустился, говорит запасной голос", "")
            else:
                add("voice", "Голос", "warn", "Silero не установлен: нажми «Установить» в настройках голоса, пока говорит запасной", "voice")
        elif engine == "edge":
            edge = a.voice._edge()
            if edge.available():
                add("voice", "Голос", "ok", "Нейроголос Edge", "")
            else:
                add("voice", "Голос", "warn", f"Edge временно недоступен ({edge.last_error or 'нет связи'}), говорит запасной голос", "")
        elif engine == "gemini":
            error = getattr(a.voice.gemini, "last_error", "")
            if not a.keys.get("gemini"):
                add("voice", "Голос", "warn", "Для голоса Gemini нужен ключ Gemini, пока говорит Руслан. Вставь ключ в «Голос» или выбери Руслана", "gemkey")
            elif error:
                add("voice", "Голос", "warn", f"Gemini временно недоступен ({error}), говорит Руслан", "")
            else:
                add("voice", "Голос", "ok", "Gemini", "")
        else:
            add("voice", "Голос", "ok" if ready else "warn", "Руслан готов" if ready else "Голос не скачан: Джей отвечает только текстом", "" if ready else "voice")
        status = getattr(a.hotkeys, "status", "off")
        combo = (a.config.get("voice.hotkey", "ctrl+alt+j") or "").upper().replace("+", " + ")
        add("hotkey", "Горячая клавиша", {"ok": "ok", "off": "warn", "busy": "warn", "bad": "bad"}.get(status, "warn"),
            {"ok": f"{combo}: нажми и говори без слова «Джей»", "off": "Выключена", "busy": f"{combo} занято другой программой, выбери другое",
             "bad": "Не разобрать сочетание"}.get(status, ""), "" if status == "ok" else "hotkey")
        sp = a.spotter
        if not a.config.get("voice.local_wake", True):
            add("wake", "Слух на «Джей»", "warn", "Выключен: всё, что слышит микрофон, уходит в облачный распознаватель", "")
        elif sp.available() and not sp.failed:
            n = sp.stats
            add("wake", "Слух на «Джей»", "ok", f"Работает на компьютере. Без обращения отброшено фраз: {n['skipped']}, с обращением отправлено: {n['heard']}")
        else:
            add("wake", "Слух на «Джей»", "warn", "Модель не скачана: пока всё уходит в облако, как раньше. Скачай (≈45 МБ), и фразы без «Джей» не будут покидать компьютер", "wake")
        stt_note = ""
        try:
            resolve_provider(a.config)
        except Exception as e:
            stt_note = str(e)
        if stt_note:
            add("stt", "Распознавание речи", "bad", stt_note[:160], "key")
        pending = len([i for i in a.timers.items if not i.get("fired")])
        add("timers", "Напоминания", "ok", f"Активных: {pending}" if pending else "Активных нет")
        t = a.tunnel
        if t.enabled:
            st = t.status()
            add("vpn", "Туннель (VPN-подписка)", {"ready": "ok", "starting": "warn"}.get(st["state"], "bad"),
                st["message"] or "Запускается", "" if st["state"] == "ready" else "vpn")
        add("autostart", "Запуск с Windows", "ok" if a.config.get("autostart") else "warn", "Включён" if a.config.get("autostart") else "Выключен: после перезагрузки Джея придётся запускать самому")
        return rows

    def report(self):
        """Отчёт для разбора ошибок: версия, состояние, последние строки журнала. Ключи и токены вырезаются."""
        import platform
        import re

        from core import paths

        a = self._app
        rows = [f"Jay {_version()} · Python {platform.python_version()} · {platform.platform()}"]
        try:
            c = a.config
            rows.append("провайдер: %s, модель: %s, голос: %s, турбо: %s, VPN: %s" % (
                c.get("provider"), c.get("model") or "по умолчанию", c.get("voice.tts_engine", "edge"),
                bool(c.get("turbo")), bool(c.get("vpn.enabled"))))
            rows.append("тайминги, мс: " + "; ".join(", ".join(f"{k} {v}" for k, v in r.items() if v is not None)
                                                      for r in list(a.controller.timings)[:5]))
        except Exception as e:
            rows.append(f"состояние недоступно: {e}")
        lines = []
        try:
            lines = (paths.LOGS / "jay.log").read_text(encoding="utf-8", errors="replace").splitlines()[-150:]
        except OSError:
            pass
        text = "\n".join(rows + ["--- журнал ---"] + lines)
        text = re.sub(r"(?i)\b(vless|vmess|trojan|ss|hysteria2?|tuic)://\S+", lambda m: m.group(1) + "://***", text)     # ссылки подписок и серверов
        text = re.sub(r"(?i)\b(https?|socks5h?|socks4)://[^\s/@]+:[^\s/@]+@", lambda m: m.group(1) + "://***@", text)      # логин:пароль в адресе прокси
        text = re.sub(r"AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|(?i:(key|token|authorization|bearer)[=: ]+)[0-9A-Za-z_\-\.]{16,}",
                      lambda m: (m.group(1) + "=" if m.group(1) else "") + "***", text)
        return {"text": text}

    def update_check(self):
        """Кнопка «Проверить обновления»: ответ человеку одной фразой."""
        if not self._app.updater.repo():
            return {"message": "Адрес GitHub не задан в config.yaml (update: repo)", "state": "off"}
        state = self._app.update_check(manual=True)
        text = {"uptodate": "Установлена последняя версия", "ready": f"Версия {state['version']} готова. Нажми «Обновить» вверху",
                "error": state.get("message") or "Не получилось проверить", "off": "Обновления выключены"}.get(state["status"], "Проверил")
        return {"message": text, "state": state["status"]}

    def update_install(self):
        return {"ok": bool(self._app.update_install())}

    def diagnose(self):
        """«Проверить связь»: пробует достучаться до нейросети по каждому маршруту и объясняет результат простыми словами."""
        a = self._app
        try:
            provider = a.brain.provider()
        except Exception as e:
            return {"ok": False, "lines": [human_error(e)], "advice": "Сначала введи ключ в «Главное»."}
        import httpx

        from core.net import explain, region_blocked, route_name

        url = provider.base + ("/models?pageSize=1" if provider.service.kind == "gemini" else "/models")
        verify = getattr(provider, "verify", True)
        lines, ok, region, key_bad = [], False, False, False
        net = a.net
        tn = a.tunnel
        if tn and tn.has_subscription():
            st = tn.status()
            alive = sum(1 for s in st["servers"] if s.get("ms") is not None)
            names = {"off": "выключен", "starting": "запускается", "ready": "работает", "error": "ошибка"}
            lines.append(f"ℹ️ Личный VPN Джея: {names.get(st['state'], st['state'])}" + (f", {st['message']}" if st["message"] else "")
                         + f". Серверов в подписке: {st['count']}, отвечают: {alive}" + ("" if st["enabled"] else " (переключатель выключен)"))
        routes = net.routes(getattr(provider, "net_name", "gemini"), with_ports=True)
        for route in routes[:6]:
            name = "через личный VPN Джея" if (a.tunnel and a.tunnel.owns(route)) else route_name(route)
            try:
                client = net.client(route, verify)
                started = time.monotonic()
                r = client.send(client.build_request("GET", url, headers=provider.headers(), timeout=httpx.Timeout(8, connect=4)))
                body = r.read().decode("utf-8", "replace")
                took = time.monotonic() - started
                if r.status_code < 400:
                    lines.append(f"✅ {name}: отвечает за {took:.1f} с")
                    ok = True
                    break
                if region_blocked(r.status_code, body):
                    lines.append(f"🚫 {name}: сервис не пускает из этого региона")
                    region = True
                elif r.status_code in (400, 401, 403):
                    lines.append(f"🔑 {name}: связь есть, но ключ не принят (HTTP {r.status_code})")
                    key_bad = True
                    break
                else:
                    lines.append(f"⚠️ {name}: HTTP {r.status_code}")
            except Exception as e:
                lines.append(f"❌ {name}: {explain(e)}")
        if ok:
            advice = ""
        elif key_bad:
            advice = "Дело в ключе: проверь, что он скопирован целиком и выдан именно для этого сервиса."
        elif region:
            advice = ("Сервис не работает из твоего региона. Включи обычный VPN на компьютере или добавь VPN-подписку во вкладке «Сеть»: "
                      "Джей будет ходить через неё сам.")
        elif a.tunnel and a.tunnel.enabled:
            advice = "Ни один путь не открылся. Проверь интернет и вкладку «Сеть»: подписка могла устареть."
        else:
            advice = "Нет связи с сервисом. Проверь интернет. Если сервис у тебя заблокирован, добавь VPN-подписку во вкладке «Сеть»."
        return {"ok": ok, "lines": lines, "advice": advice}

    # ---- личный туннель по VPN-подписке (всё применяется сразу, без кнопки «Сохранить»)

    def vpn_status(self):
        return self._app.tunnel.status()

    def vpn_set(self, text):
        """Проверить и сохранить подписку (ссылка или текст). Возвращает {ok, count, skipped} или {ok: False, error}."""
        try:
            info = self._app.tunnel.set_subscription(str(text or ""))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            log.exception("подписка")
            return {"ok": False, "error": f"Не получилось: {str(e)[:150]}"}
        self._app.config.set("vpn.enabled", True)           # человек добавил подписку - значит хочет её использовать
        self._app.tunnel.restart()
        return {"ok": True, **info}

    def vpn_enable(self, on):
        self._app.config.set("vpn.enabled", bool(on))
        self._app.tunnel.restart()
        return self._app.tunnel.status()

    def vpn_select(self, key):
        self._app.tunnel.select(str(key or ""))
        return self._app.tunnel.status()

    def vpn_refresh(self):
        self._app.tunnel.request_refresh()
        return True

    def vpn_clear(self):
        self._app.config.set("vpn.enabled", False)
        self._app.config.set("vpn.selected", "")
        self._app.tunnel.clear_subscription()
        return self._app.tunnel.status()

    # ---- свой сервер по SSH

    def server_state(self):
        s = self._app.server
        return {**s.settings(), "has_key": bool(s.public_key()), "public_key": s.public_key()}

    def server_save(self, host, user, port):
        return {"ok": not (err := self._app.server.save(host, user, port)), "error": err}

    def server_make_key(self):
        try:
            return {"ok": True, "public_key": self._app.server.make_key()}
        except Exception as e:
            return {"ok": False, "error": str(e)[:200]}

    def server_test(self):
        try:
            return {"ok": True, "text": self._app.server.overview()}
        except Exception as e:
            return {"ok": False, "text": str(e)[:300]}

    # ---- умный дом

    def home_list(self):
        return self._app.home.public()

    def home_add(self, name, ip, token, kind):
        err = self._app.home.add(name, ip, token, kind)
        return {"ok": not err, "error": err}

    def home_cloud(self, user, password, region):
        """Войти в аккаунт Xiaomi и показать устройства с токенами. Пароль нигде не сохраняется."""
        from core import xiaomi_cloud as xc

        try:
            devices = xc.fetch_devices(str(user or ""), str(password or ""), str(region or "de"))
        except xc.NeedsApproval as e:
            return {"ok": False, "error": "Xiaomi просит подтвердить вход. Открой ссылку, подтверди и повтори.", "url": e.url, "devices": []}
        except xc.CloudError as e:
            return {"ok": False, "error": str(e), "url": "", "devices": []}
        except Exception as e:
            return {"ok": False, "error": "Не получилось: " + str(e)[:120], "url": "", "devices": []}
        self._cloud_found = devices
        return {"ok": True, "error": "" if devices else "Устройств с адресом в сети не найдено. Попробуй другой регион.", "url": "",
                "devices": [{"i": i, "name": d["name"], "ip": d["ip"], "model": d["model"], "kind": d["kind"]} for i, d in enumerate(devices)]}

    def home_cloud_add(self, index):
        items = getattr(self, "_cloud_found", [])
        try:
            d = items[int(index)]
        except (IndexError, ValueError, TypeError):
            return {"ok": False, "error": "Список устарел, войди заново."}
        if not d["kind"]:
            return {"ok": False, "error": "Джей пока не умеет управлять этой моделью (" + d["model"] + ")."}
        err = self._app.home.add(d["name"] or d["model"], d["ip"], d["token"], d["kind"])
        return {"ok": not err, "error": err}

    def home_remove(self, name):
        self._app.home.remove(str(name or ""))
        return self._app.home.public()

    def home_test(self, name):
        return self._app.home.run(str(name or ""), "status")

    def download_voice(self):
        """Докачка голоса Руслан в фоне; прогресс уходит в окно событием voice_dl."""
        voice_id = piper.VOICE
        emit = self._app.bridge.emit

        def work():
            last = [0]

            def progress(done, total):
                pct = int(done * 100 / total) if total else 0
                if pct != last[0]:
                    last[0] = pct
                    emit("voice_dl", {"id": voice_id, "percent": pct})

            try:
                piper.download(voice_id, proxy=self._app.download_proxy(), progress=progress)
                emit("voice_dl", {"id": voice_id, "done": True})
            except Exception as e:
                emit("voice_dl", {"id": voice_id, "error": str(e)[:200]})

        threading.Thread(target=work, daemon=True, name="voice-download").start()
        return True

    def install_silero(self):
        """Установка Silero в фоне: torch (pip) и модель. Прогресс уходит событием silero_dl."""
        emit = self._app.bridge.emit

        def work():
            last = [("", -1)]

            def progress(stage, pct):
                if (stage, pct) != last[0]:
                    last[0] = (stage, pct)
                    emit("silero_dl", {"stage": stage, "percent": pct})

            try:
                silero.setup(progress, proxy=self._app.download_proxy())
                self._app.voice.silero = None            # заново: сбросить прежний отказ
                emit("silero_dl", {"done": True})
            except Exception as e:
                emit("silero_dl", {"error": str(e)[:200]})

        threading.Thread(target=work, daemon=True, name="silero-install").start()
        return True

    def download_wake(self):
        self._app.fetch_wake_model()
        return True

    def save_settings(self, data):
        try:
            self._app.apply_settings(data or {})
            return {"ok": True, "settings": self.get_settings()}
        except Exception as e:
            log.exception("настройки")
            return {"ok": False, "message": str(e)}

    def save_and_check(self, data):
        saved = self.save_settings(data)
        if not saved["ok"]:
            return saved
        try:
            saved["message"] = self._app.brain.check()
        except Exception as e:
            saved.update(ok=False, message=human_error(e))
        if saved["settings"]["stt_note"]:
            saved["message"] += " " + saved["settings"]["stt_note"]
        return saved

    def send_text(self, text):
        text = str(text).strip()[:2000]
        if text:
            self._app.controller.send_text(text)
        return True

    def stop_dictation(self):
        self._app.dictation.tool("off")
        return True

    def orb_click(self):
        self._app.controller.manual_listen()
        return True

    def interrupt(self):
        self._app.controller.stop_all()
        return True

    def mic_test(self):
        self._app.controller.start_calibration()
        return True

    def voice_debug(self):
        c = self._app.controller
        return {"phrases": list(c.phrases), "timings": list(c.timings), "mic": self._app.mic_status}

    def summary(self):
        a = self._app
        return {"programs": [{"name": i["name"], "source": i["source"]} for i in a.catalog.all()],
                "top": a.memory.top(10), "facts": a.memory.facts(), "prefs": a.memory.prefs(),
                "habits": a.memory.habits(), "scenarios": [a.scenarios.describe(s) for s in a.scenarios.all().values()]}

    def cleanup_select(self, scan_id, ids):
        return {"ok": self._app.cleaner.select(scan_id, list(ids or []))}

    def cleanup_run(self, scan_id, ids):
        """Кнопка «Очистить» в карточке: выбранные галочками категории, включая рискованные."""
        ok, text = self._app.cleaner.run(scan_id, list(ids or []))
        return {"ok": ok, "text": text}

    def secjob_stop(self):
        return {"ok": True, "text": self._app.defender.cancel()}

    def cleanup_cancel(self, scan_id):
        return {"ok": self._app.cleaner.cancel(scan_id)}

    def pc_data(self, period="week"):
        """Окно «Мой компьютер»: загрузка, характеристики, советы, статистика."""
        return self._safe(lambda: self._app.pc.data(period if period in ("today", "week", "month") else "week"), {})

    def pc_live(self):
        def both():
            live = self._app.pc.live()                     # один замер на оба ответа: иначе загрузка процессора считается по крошечному окну
            return {"live": live, "advice": self._app.pc.advice(live)}

        return self._safe(both, {})

    def pc_stats_clear(self):
        self._app.stats.clear()
        return {"ok": True}

    def briefing_now(self):
        """Кнопка «Показать сводку сейчас»."""
        return {"ok": bool(self._app.briefing.now_manual())}

    def remove_pref(self, key):
        self._app.memory.remove_pref(str(key))
        return self.summary()

    def add_fact(self, text):
        self._app.memory.add_fact(str(text))
        return self.summary()

    def edit_fact(self, fact_id, text):
        self._app.memory.edit_fact(str(fact_id), str(text))
        return self.summary()

    def forget_habit(self, name):
        self._app.memory.forget_habit(str(name))
        return self.summary()

    def scenario_save(self, name, text):
        """Редактор сценариев: шаги по одному в строке («open_app {"name":"Steam"}»)."""
        steps = [line.strip() for line in str(text or "").splitlines() if line.strip()]
        try:
            self._app.scenarios.save(str(name), steps)
            error = ""
        except ValueError as e:
            error = str(e)
        return {**self.summary(), "error": error}

    def scenario_delete(self, name):
        ok = self._app.scenarios.delete(str(name))
        return {**self.summary(), "error": "" if ok else "Встроенный сценарий убирается только в config.yaml"}

    def scenario_run(self, name):
        threading.Thread(target=lambda: self._app.brain.registry.execute("run_scenario", {"name": str(name)}), daemon=True).start()
        return True

    def remove_fact(self, fact_id):
        self._app.memory.remove_fact(str(fact_id))
        return self.summary()

    def rescan(self):
        threading.Thread(target=self._app.catalog.scan, daemon=True).start()
        return True

    def open_url(self, url):
        url = str(url)
        if url.startswith(("http://", "https://")):
            from tools import win

            win.open_url(url)
        return True

    def open_file(self, url):
        """Ссылки из чата: файл или его папка, только внутри личных папок."""
        from tools import files, win

        url = str(url)
        path = files.path_from_url(url)
        if not files.allowed(path):
            return False
        if url.startswith("folder:"):
            win.launch(path)
        elif url.startswith("file:") and Path(path).is_file():
            win.launch(path)
        else:
            return False
        return True

    # ---- перемещение и размер окна (жест мыши ведёт интерфейс, см. app.js)
    def _frame_call(self, name, *args):
        frame = getattr(self._app, "frame", None)
        if not frame:
            return False
        try:
            return bool(getattr(frame, name)(*args))
        except Exception:
            if not getattr(self, "_win_logged", False):             # один раз в журнал, без шума на каждое движение мыши
                self._win_logged = True
                log.exception("окно: %s", name)
            return False

    def win_begin(self):
        return self._frame_call("begin")

    def win_apply(self, mode, dx, dy):
        return self._frame_call("apply", str(mode), float(dx), float(dy))

    def win_end(self):
        return self._frame_call("end")

    def fit_window(self, width, height=0):
        """Интерфейс просит окно пошире: в ответе таблица или код, которые не помещаются."""
        return self._app.fit_window(min(float(width or 0), 1100.0), min(float(height or 0), 1100.0))

    def win_reset(self):
        return self._frame_call("reset")

    def turbo_set(self, on):
        return {"turbo": self._app.set_turbo(bool(on))}

    def hide(self):
        self._app.hide()
        return True
