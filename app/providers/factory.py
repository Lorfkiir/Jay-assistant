from .base import ProviderError
from .catalog import SERVICES
from .gemini import Gemini
from .openai_compat import OpenAICompat

KINDS = {"gemini": Gemini, "openai": OpenAICompat}


def create(net, config, keys, provider_id=None):
    pid = provider_id or config.get("provider", "gemini")
    service = SERVICES.get(pid)
    if not service or not service.chat:
        raise ProviderError(f"Неизвестная нейросеть: {pid}")
    key = keys.get(pid)
    if not key:
        raise ProviderError(f"Нет ключа API для {service.title}. Открой настройки и вставь ключ.")
    selected = pid == config.get("provider")
    model = (config.get("model") or "") if selected else ""
    return KINDS[service.kind](net, service, key, model, mode="fast")      # режим один — быстрый
