"""Общий механизм «подготовил → человек сказал отдельное да → выполнил». Раньше он был написан пять раз (файлы, очистка, безопасность,
Защитник, код) со своими сроками и текстами, и в одном месте (правка кода) проверка «да» в следующей реплике вообще отсутствовала."""
import time


class Pending:
    """Одно подготовленное действие. take() отдаёт его только в СЛЕДУЮЩЕЙ реплике человека и не позже ttl секунд."""

    def __init__(self, turns=None, ttl=900, clock=time.monotonic):
        self.turns, self.ttl, self.clock = turns, ttl, clock
        self.payload = None
        self._turn = 0
        self._at = 0.0

    def arm(self, payload):
        self.payload, self._turn, self._at = payload, (self.turns() if self.turns else 0), self.clock()

    def clear(self):
        self.payload = None

    def __bool__(self):
        return self.payload is not None and self.clock() - self._at <= self.ttl

    def take(self):
        """(payload, None) — можно выполнять; (None, причина) — нельзя. Успешный take сбрасывает действие."""
        if self.payload is None:
            return None, "none"
        if self.clock() - self._at > self.ttl:
            self.payload = None
            return None, "expired"
        if self.turns and self.turns() <= self._turn:
            return None, "same_turn"              # человек ещё ничего не ответил: «да» от самой нейросети не считается
        payload, self.payload = self.payload, None
        return payload, None
