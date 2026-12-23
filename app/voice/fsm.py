"""Конечный автомат диалога. Чистая логика: время передаётся снаружи."""
import logging
from dataclasses import dataclass

log = logging.getLogger("fsm")

IDLE, LISTENING, RECOGNIZING, THINKING, SPEAKING, DIALOG = (
    "IDLE", "LISTENING", "RECOGNIZING", "THINKING", "SPEAKING", "DIALOG")


@dataclass
class Ticket:
    started: float
    ended: float
    barge: bool = False
    epoch: int = 0
    counted: bool = False   # учтён в очереди распознавания (pending)


@dataclass
class Window:
    kind: str            # listen | dialog
    since: float
    until: float
    HOLD_EXTRA = 2.5     # фраза, начатая внутри окна, может продлить его не дольше, чем на столько

    def covers(self, t):
        return self.since - 0.3 <= t <= self.until


@dataclass
class Decision:
    kind: str            # query | beep | ignore | not_heard
    text: str = ""
    reason: str = ""


class StateMachine:
    def __init__(self, wake, listen_s=6.0, dialog_s=3.5, max_state_s=25.0, on_change=lambda old, new: None):
        self.wake, self.listen_s, self.dialog_s, self.max_state_s = wake, listen_s, dialog_s, max_state_s
        self.on_change = on_change
        self.state, self.entered = IDLE, 0.0
        self.window = None
        self.hold = False        # идёт фраза, начатая внутри окна: окно не закрывать
        self.pending = 0
        self.epoch = 0           # растёт при сбросе: старые фразы отбрасываются

    def _go(self, state, now, why):
        old = self.state
        self.state, self.entered = state, now
        log.info("%s -> %s (%s)", old, state, why)
        self.on_change(old, state)

    def _reset(self):
        self.window, self.hold, self.pending = None, False, 0
        self.epoch += 1

    def manual(self, now):
        """Клик по шару или Ctrl+Alt+J."""
        self._reset()
        self.window = Window("listen", now, now + self.listen_s)
        self._go(LISTENING, now, "вызов вручную")

    def direct(self, now):
        """Запрос текстом."""
        self._reset()
        self._go(THINKING, now, "текстовый запрос")

    def interrupt(self, now, why="прерывание"):
        self._reset()
        self._go(IDLE, now, why)

    def phrase_started(self, now):
        if self.window and self.window.covers(now):
            self.hold = True

    def phrase_dropped(self, now):
        self.hold = False

    def phrase_ended(self, started, now, voice_interrupt=False):
        self.hold = False
        if self.state == THINKING:
            return Ticket(started, now, True, self.epoch) if voice_interrupt else None
        if self.state == SPEAKING:
            return Ticket(started, now, True, self.epoch) if voice_interrupt else None
        self.pending += 1
        if self.state != RECOGNIZING and (self.state != IDLE or self.window):   # обычная речь без «Джей» состояние не меняет
            self._go(RECOGNIZING, now, "конец фразы")
        return Ticket(started, now, voice_interrupt, self.epoch, True)

    def _rest_state(self, now, why):
        """Вернуться в окно (если оно ещё живо) или в IDLE; при очереди фраз - остаться в RECOGNIZING."""
        if self.pending:
            return
        if self.window and now <= self.window.until:
            target = LISTENING if self.window.kind == "listen" else DIALOG
        else:
            self.window, target = None, IDLE
        if target != self.state:
            self._go(target, now, why)

    def _accept(self, now, text, why):
        self.window, self.pending = None, 0
        self.epoch += 1
        self._go(THINKING, now, why)
        return Decision("query", text)

    def recognized(self, ticket, text, now) -> Decision:
        if ticket.epoch != self.epoch:
            return Decision("ignore", reason="фраза устарела")
        addressed, rest = self.wake.parse(text)
        if ticket.barge and self.state in (SPEAKING, THINKING):
            if not addressed:
                return Decision("ignore", reason="нет обращения")
            if rest:
                return self._accept(now, rest, "перебил голосом")
            self.manual(now)
            return Decision("beep", reason="перебил голосом")
        # если ответ закончился, пока шло распознавание, фраза идёт обычным путём
        if ticket.counted:
            self.pending = max(0, self.pending - 1)
        if self.state in (THINKING, SPEAKING):
            return Decision("ignore", reason="ассистент занят")
        # фраза закончилась в «хвосте» речи Джея: это может быть его эхо, окно без имени ей не положено
        window = self.window if self.window and self.window.covers(ticket.started) and not ticket.barge else None
        if addressed and rest:
            return self._accept(now, rest, "обращение с запросом")
        if addressed:
            self.window = Window("listen", ticket.ended, now + self.listen_s)
            self._go(LISTENING, now, "только имя")
            return Decision("beep", reason="только имя")
        if window:
            if len(text.strip()) >= (3 if window.kind == "dialog" else 1):
                return self._accept(now, text.strip(), f"окно {window.kind}")
            if window.kind == "listen":                 # после «Джей» ждём команду; окно диалога пустыми звуками не продлевается
                window.until = max(window.until, now + 3)
            self._rest_state(now, "пустой результат")
            return Decision("not_heard" if window.kind == "listen" else "ignore", reason="пусто")
        self._rest_state(now, "игнор")
        return Decision("ignore", reason="нет обращения" if text.strip() else "пусто")

    def failed(self, ticket, now):
        """Распознавание не удалось."""
        if ticket.epoch != self.epoch:
            return
        if not ticket.counted:
            return
        self.pending = max(0, self.pending - 1)
        if self.state == RECOGNIZING and not self.pending:
            self.window = None
            self._go(IDLE, now, "ошибка распознавания")

    def touch(self, now):
        """Любая активность ответа (токены, озвученные фразы) продлевает аварийный таймаут."""
        if self.state in (THINKING, SPEAKING):
            self.entered = now

    def audio_started(self, now):
        if self.state == THINKING:
            self._go(SPEAKING, now, "первое аудио")

    def finished(self, now, end_dialog=False):
        if self.state not in (THINKING, SPEAKING):
            return
        self._reset()
        if end_dialog:
            self._go(IDLE, now, "диалог завершён")
        else:
            self.window = Window("dialog", now, now + self.dialog_s)
            self._go(DIALOG, now, "окно диалога")

    def open_dialog(self, now):
        """Окно «без имени» после объявления (напоминания): можно сразу ответить «отложи на пять минут»."""
        if self.state != IDLE:
            return
        self.window = Window("dialog", now, now + self.dialog_s + 3)
        self._go(DIALOG, now, "окно после напоминания")

    def tick(self, now):
        """Возвращает 'abort', если сработал аварийный таймаут."""
        if self.state == IDLE:
            return None
        if now - self.entered > self.max_state_s:
            self.interrupt(now, "аварийный таймаут")
            return "abort"
        if self.state in (LISTENING, DIALOG) and self.window and now > self.window.until + (Window.HOLD_EXTRA if self.hold else 0):
            self.window = None
            self._go(IDLE, now, "таймаут окна")
        return None
