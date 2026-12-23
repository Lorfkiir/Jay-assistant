"""Постоянно открытый микрофон с переоткрытием при сбое."""
import logging
import queue
import threading
import time

log = logging.getLogger("mic")


def devices():
    try:
        import sounddevice as sd

        default_api = sd.query_hostapis(0)["name"]
        out = []
        for d in sd.query_devices():
            if d["max_input_channels"] > 0 and sd.query_hostapis(d["hostapi"])["name"] == default_api:
                out.append(d["name"])
        return out
    except Exception as e:
        log.warning("список устройств: %s", e)
        return []


class Microphone:
    def __init__(self, get_device, on_frame, on_status, can_reinit=lambda: True, busy_by_other=lambda: ""):
        self.get_device, self.on_frame, self.on_status = get_device, on_frame, on_status
        self.can_reinit = can_reinit
        self.busy_by_other = busy_by_other      # имя программы, которая сейчас пишет с микрофона; пусто — никто
        self._restart = threading.Event()
        self._wake = threading.Event()
        self._force_until = 0.0
        self._fails = 0
        self.fallback = ""
        self.yielded = ""

    def restart(self):
        self._restart.set()

    def force(self, seconds=90.0):
        """Человек сам позвал Джея (кнопка, горячая клавиша): слушаем, даже если микрофон занят другой программой."""
        self._force_until = time.monotonic() + seconds
        self._wake.set()

    def _other(self):
        if time.monotonic() < self._force_until:
            return ""
        try:
            return self.busy_by_other() or ""
        except Exception:
            return ""

    def run(self, stop):
        while not stop.is_set():
            other = self._other()
            if other:
                # Микрофон занят другой программой (звонок, запись, игра): Джей не держит устройство вовсе,
                # чтобы не мешать ей и не конкурировать за него. Как только она закончит, он вернётся сам.
                if self.yielded != other:
                    self.yielded = other
                    self.on_status(True, f"Микрофон занят: {other}. Джей слушает после неё (кнопка или горячая клавиша — сразу)")
                self._wake.wait(1.5)
                self._wake.clear()
                continue
            self.yielded = ""
            try:
                self._session(stop)
            except Exception as e:
                self._fails += 1
                # частые пересоздания PortAudio и открытия устройства сами мешают другим программам: ждём всё дольше
                delay = min(30.0, 2.0 * 2 ** min(self._fails - 1, 4))
                log.warning("микрофон: %s (повтор через %.0f с)", e, delay)
                self.on_status(False, f"Микрофон недоступен: {e}. Переподключаюсь…")
                stop.wait(delay)
                if self._fails in (1, 3, 6) or self._fails % 10 == 0:
                    self._reinit()

    def _reinit(self):
        # PortAudio видит новые устройства только после перезапуска
        try:
            import sounddevice as sd

            if self.can_reinit():
                sd._terminate()
                sd._initialize()
        except Exception:
            log.exception("перезапуск PortAudio")

    def _device_index(self, sd):
        name = self.get_device()
        if not name:
            return None
        for i, d in enumerate(sd.query_devices()):
            if d["name"] == name and d["max_input_channels"] > 0:
                return i
        # выбранное устройство отключили: лучше говорить в микрофон по умолчанию, чем остаться глухим
        log.warning("устройство «%s» не найдено, использую устройство по умолчанию", name)
        self.fallback = name
        return None

    def _session(self, stop):
        import sounddevice as sd

        frames = queue.Queue(maxsize=200)

        def callback(data, count, time_info, status):
            try:
                frames.put_nowait(bytes(data))
            except queue.Full:
                pass

        self._restart.clear()
        self.fallback = ""
        with sd.RawInputStream(samplerate=16000, blocksize=480, channels=1, dtype="int16",
                               device=self._device_index(sd), callback=callback) as stream:
            self.on_status(True, f"Микрофон «{self.fallback}» не найден, работаю с устройством по умолчанию"
                           if self.fallback else "Микрофон работает")
            self._fails = 0
            checked = time.monotonic()
            while not stop.is_set() and not self._restart.is_set():
                try:
                    frame = frames.get(timeout=2)
                except queue.Empty:
                    raise RuntimeError("нет данных с устройства") from None
                if time.monotonic() - checked > 1.5:
                    checked = time.monotonic()
                    if self._other():
                        return                              # устройство закрывается; run() подождёт, пока оно освободится
                if not stream.active:
                    raise RuntimeError("поток остановлен")
                try:
                    self.on_frame(frame)
                except Exception:
                    log.exception("обработка кадра")
