"""Диктовка: пока режим включён, всё, что ты говоришь без слова «Джей», печатается в активное окно.
Фразы со словом «Джей» идут как обычные команды (в том числе «Джей, закончи диктовку»)."""
import logging
import threading
import time

log = logging.getLogger("dictation")


class Dictation:
    def __init__(self, backend, emit=lambda name, data: None, clock=time.monotonic, idle_s=300, settle=0.18, sleep=time.sleep):
        self.backend, self.emit, self.clock, self.idle_s, self.settle, self.sleep = backend, emit, clock, idle_s, settle, sleep
        self.on = False
        self.last = 0.0
        self._lock = threading.Lock()

    def tool(self, action="on"):
        action = str(action or "on").strip().lower()
        if action in ("on", "start", "вкл"):
            self.on, self.last = True, self.clock()
            self.emit("dictation", True)
            return ("Диктовка включена: всё, что скажешь без слова «Джей», печатаю в активное окно. Скажи «Джей, закончи диктовку», "
                    "когда хватит. Предупреди человека, что окно с курсором должно быть активным.")
        if action in ("off", "stop", "выкл"):
            was, self.on = self.on, False
            self.emit("dictation", False)
            return "Диктовку выключил." if was else "Диктовка и так выключена."
        return "Ошибка: action = on или off."

    def type(self, text):
        """Вставляет фразу через буфер обмена; прежнее содержимое буфера возвращается."""
        text = " ".join(str(text or "").split())
        if not text or not self.on:
            return False
        with self._lock:
            self.last = self.clock()
            try:
                previous = self.backend.get_clipboard()
            except Exception:
                previous = None
            try:
                self.backend.set_clipboard(text + " ")
                self.backend.hotkey("ctrl+v")
                self.sleep(self.settle)                   # дать окну забрать буфер, прежде чем его вернуть
            finally:
                if previous is not None:
                    try:
                        self.backend.set_clipboard(previous)
                    except Exception:
                        log.info("буфер обмена не вернулся")
        return True

    def expired(self):
        """Забыли выключить: через несколько минут тишины режим гаснет сам, чтобы случайные слова не печатались в чужие окна."""
        if self.on and self.clock() - self.last > self.idle_s:
            self.on = False
            self.emit("dictation", False)
            return True
        return False
