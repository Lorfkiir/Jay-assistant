"""События Python -> JS. До загрузки окна накапливаются в очереди."""
import collections
import json
import logging
import threading

log = logging.getLogger("bridge")


class Bridge:
    def __init__(self, limit=300):
        self.queue = collections.deque(maxlen=limit)
        self.latest = {}                  # частые события: важно только последнее
        self.window = None
        self._retry = []                  # пачка, которую не удалось доставить: уходит первой, мимо ограниченной очереди
        self._ready = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()

    def emit(self, kind, data):
        with self._lock:
            if kind in ("level", "answer"):
                self.latest[kind] = data
            else:
                if kind == "answer_done" and "answer" in self.latest:
                    self.queue.append(["answer", self.latest.pop("answer")])
                if kind == "chat" and "answer" in self.latest:
                    self.queue.append(["answer", self.latest.pop("answer")])
                self.queue.append([kind, data])
        self._wake.set()

    def ready(self):
        self._ready.set()
        self._wake.set()

    def drain(self):
        with self._lock:
            batch = self._retry + list(self.queue) + [[k, v] for k, v in self.latest.items()]
            self._retry = []
            self.queue.clear()
            self.latest.clear()
        return batch

    def pump(self, stop):
        while not stop.is_set():
            self._wake.wait(0.2)
            self._wake.clear()
            if not self._ready.is_set() or not self.window:
                continue
            batch = self.drain()
            if batch:
                try:
                    self.window.evaluate_js(f"window.jayEvents({json.dumps(batch, ensure_ascii=False)})")
                except Exception as e:
                    log.warning("интерфейс: %s", e)
                    with self._lock:                         # сохранить пачку, чтобы карточки и ответы не пропали (без потерь из-за maxlen)
                        self._retry = batch + self._retry
                    stop.wait(1)
            stop.wait(0.05)
