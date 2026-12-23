import json
from dataclasses import dataclass, field

from core.net import ApiError, NetError, route_name


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    """Один ответ модели: накапливается во время стрима."""
    text: str = ""
    calls: list = field(default_factory=list)
    raw: object = None          # то, что нужно вернуть сервису без изменений
    model: str = ""
    route: str = ""


class ProviderError(Exception):
    pass


def iter_sse(response):
    """Строки data: из SSE -> разобранный JSON."""
    for line in response.iter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        if data:
            try:
                yield json.loads(data)
            except ValueError:
                continue


def api_message(body: str) -> str:
    try:
        data = json.loads(body)
        if isinstance(data, list):
            data = data[0]
        err = data.get("error", data)
        if isinstance(err, str):
            return err
        return str(err.get("message") or err)[:300]
    except (ValueError, AttributeError, IndexError):
        return body.strip()[:300] or "без описания"


def human_error(error: Exception) -> str:
    """Реальная причина и маршрут, без общих фраз."""
    if isinstance(error, ApiError):
        message = api_message(error.body)
        low = message.lower()
        if "location is not supported" in low or "country, region" in low:
            title = "Сервис недоступен из этого региона. Включи VPN на компьютере или добавь VPN-подписку в настройках, вкладка «Сеть»"
        elif error.status == 401 or "api key not valid" in low or "api_key_invalid" in error.body.lower():
            title = "Ключ не принят"
        elif error.status == 403:
            title = "Доступ запрещён"
        elif error.status == 402:
            title = "На счёте сервиса нет средств"
        elif error.status == 404:
            title = "Модель или адрес не найдены"
        elif error.status == 429:
            title = "Превышен лимит запросов"
        elif error.status >= 500:
            title = "Ошибка на стороне сервиса"
        else:
            title = "Сервис отклонил запрос"
        return f"{title}. HTTP {error.status}: {message} (маршрут: {route_name(error.route)})"
    if isinstance(error, NetError):
        return f"Не достучался до сервиса. {error}"
    return str(error) or type(error).__name__


def spoken_error(error: Exception) -> str:
    """Короткая фраза для голоса: что именно не так (ключ, лимит, сеть), а не вечное «нет связи»."""
    message = human_error(error)
    low = message.lower()
    if "нет ключа" in low:
        return "Нужен ключ. Открой настройки."
    if isinstance(error, ApiError):
        if "регион" in low:
            return "Сервис недоступен из этого региона. Включи VPN."
        if error.status in (401, 403):
            return "Ключ не принят. Открой настройки."
        if error.status == 402:
            return "На счёте сервиса нет средств."
        if error.status == 429:
            return "Превышен лимит запросов. Подожди немного."
        if error.status >= 500:
            return "Сервис нейросети сейчас не отвечает."
        return "Нейросеть отклонила запрос. Подробности на экране."
    if isinstance(error, NetError):
        return "Нет связи с нейросетью. Подробности на экране."
    return "Нейросеть не ответила. Подробности на экране."


def model_unavailable(error: ApiError) -> bool:
    low = error.body.lower()
    if error.status == 404:
        return True
    if error.status in (429, 503, 500):
        return True
    return error.status == 400 and "model" in low and any(
        s in low for s in ("not found", "decommission", "not supported", "does not exist"))
