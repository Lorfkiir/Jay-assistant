"""Воспроизведение: один выходной поток на всю реплику, мгновенная остановка."""
import logging
import threading
import time

import numpy as np

from . import sounds

log = logging.getLogger("player")


class Output:
    """Открытый поток вывода. Звук между предложениями идёт без щелчков и повторного открытия устройства."""

    level = 1.0                               # текущая громкость: меняется плавно, без щелчков при затухании и обрыве
    faded = False

    def __init__(self, player, rate, gate=True):
        import sounddevice as sd

        self.player, self.gate, self.aborted, self.faded = player, gate, False, False
        self.stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", latency=0.1)
        self.stream.start()
        player._enter(gate)

    def write(self, samples, stop=lambda: False) -> bool:
        samples = np.ascontiguousarray(samples, dtype=np.int16).reshape(-1, 1)
        step = 1200
        for i in range(0, len(samples), step):
            if stop():
                self._fade_out(samples[i:i + 600])
                self.aborted = True
                return False
            chunk = samples[i:i + step]
            self.stream.write(self._shaped(chunk, self.player.gain if self.gate else 1.0))
        return True

    def _shaped(self, chunk, target):
        """Громкость плавно идёт к цели внутри куска: приглушение и возврат не щёлкают."""
        if abs(target - self.level) < .002 and target > .999:
            self.level = 1.0
            return chunk
        ramp = np.linspace(self.level, target, len(chunk), endpoint=False, dtype=np.float32).reshape(-1, 1)
        self.level = target
        return (chunk.astype(np.float32) * ramp).astype(np.int16)

    def _fade_out(self, tail):
        """Обрыв речи (перебили, «стоп»): последние миллисекунды затухают до нуля, а не обрезаются резко."""
        if len(tail) < 8:
            return
        try:
            ramp = np.linspace(self.level, 0.0, len(tail), endpoint=False, dtype=np.float32).reshape(-1, 1)
            self.stream.write((tail.astype(np.float32) * ramp).astype(np.int16))
            self.faded = True
        except Exception:
            log.debug("затухание не записалось", exc_info=True)

    def close(self, abort=False):
        try:
            if (abort or self.aborted) and not self.faded:
                self.stream.abort()
            else:
                self.stream.stop()          # дожидается, пока доиграет буфер
            self.stream.close()
        except Exception:
            log.exception("закрытие потока вывода")
        finally:
            self.player._leave(self.gate)


class Player:
    def __init__(self):
        self.active = 0
        self.last_end = 0.0
        self.gain = 1.0              # <1: речь приглушена, пока человек перебивает
        self._lock = threading.Lock()

    def _enter(self, gate):
        if gate:
            with self._lock:
                self.active += 1

    def _leave(self, gate):
        if gate:
            with self._lock:
                self.active -= 1
                self.last_end = time.monotonic()

    def busy(self, tail: float) -> bool:
        return self.active > 0 or time.monotonic() - self.last_end < tail

    def open(self, rate, gate=True) -> Output:
        return Output(self, rate, gate)

    def play(self, samples, rate, stop=lambda: False, on_start=None, gate=True):
        out = self.open(rate, gate)
        try:
            if on_start:
                on_start()
            out.write(samples, stop)
        finally:
            out.close()

    def beep(self, name="listen"):
        def work():
            try:
                samples, rate = sounds.read_wav(sounds.generate() / f"{name}.wav")
                try:
                    self.play(samples, rate, gate=False)
                except Exception:
                    import winsound

                    winsound.PlaySound(sounds.wav_bytes(samples, rate), winsound.SND_MEMORY)
            except Exception:
                log.exception("сигнал не проигран")

        threading.Thread(target=work, daemon=True).start()
