"""«Посмотри на экран»: снимок экрана уходит в облачную модель вместе с вопросом, и только по просьбе человека.
Снимок живёт ровно один ответ: в историю диалога и на диск он не попадает."""
import base64
import io
import logging

from core.util import IS_WINDOWS

log = logging.getLogger("vision")

MAX_SIDE = 1600
QUALITY = 72


def grab_screen():
    """Снимок основного экрана (PIL). В Windows весь основной монитор."""
    from PIL import ImageGrab
    return ImageGrab.grab()


def encode(image, max_side=MAX_SIDE, quality=QUALITY):
    """JPEG в base64 с уменьшением до разумного размера: хватает, чтобы читать текст, и недорого по трафику."""
    image = image.convert("RGB")
    w, h = image.size
    scale = min(1.0, max_side / max(w, h))
    if scale < 1.0:
        image = image.resize((max(1, round(w * scale)), max(1, round(h * scale))))
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class Vision:
    def __init__(self, push, grab=grab_screen, windows=IS_WINDOWS):
        self.push, self.grab, self.windows = push, grab, windows

    def look(self, question=""):
        if not self.windows:
            return "Ошибка: снимок экрана доступен только в Windows."
        try:
            data = encode(self.grab())
        except Exception as e:
            log.info("снимок экрана: %s", e)
            return "Ошибка: не получилось сделать снимок экрана."
        self.push(data)
        ask = f" Вопрос человека: {question.strip()[:300]}." if question and question.strip() else ""
        return ("Снимок экрана приложен к этому сообщению. Опиши и объясни по нему то, о чём спросил человек, коротко и по делу; "
                "не выдумывай то, чего на снимке не видно. Пароли, номера карт и личные данные с экрана не зачитывай." + ask)
