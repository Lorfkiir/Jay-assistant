"""Любой OpenAI-совместимый сервис: SSE + tool calling."""
import json
import logging
import uuid

import httpx

from core.net import ApiError, NetError, explain
from .base import ProviderError, Reply, ToolCall, iter_sse, model_unavailable

log = logging.getLogger("openai")


def parse_args(raw):
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        log.warning("аргументы инструмента не JSON: %.200s", raw)
        return {}


class OpenAICompat:
    verify = True

    def __init__(self, net, service, key, model="", base="", mode="smart"):
        self.net, self.service, self.key, self.mode = net, service, key, mode
        self.base = (base or service.base).rstrip("/")
        if not self.base:
            raise ProviderError("Не указан URL сервиса (настройки → Дополнительно)")
        self.models = [model] if model else [m for m in service.chain(mode) if m]
        if not self.models:
            raise ProviderError("Не указана модель (настройки → Дополнительно)")
        if model:
            self.models += [m for m in service.chain(mode) if m and m != model]
        self.preferred = None

    @property
    def net_name(self):
        local = any(h in self.base for h in ("//127.0.0.1", "//localhost"))
        return ("local-" if local else "") + self.service.id

    def headers(self):
        return {"Authorization": f"Bearer {self.key}"}

    def warm(self):
        self.net.request(self.net_name, "GET", f"{self.base}/models", headers=self.headers(), timeout=6,
                         verify=self.verify)

    def messages(self, system, history):
        out = [{"role": "system", "content": system}]
        pending_images = []

        def flush_images():
            if pending_images:
                out.append({"role": "user", "content": [{"type": "text", "text": "Снимок экрана по просьбе человека."}] + [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}} for img in pending_images]})
                pending_images.clear()

        for m in history:
            if m["role"] != "tool":
                flush_images()
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                item = {"role": "assistant", "content": m.get("text") or ""}
                if m.get("calls"):
                    item["tool_calls"] = [
                        {"id": c.id, "type": "function",
                         "function": {"name": c.name, "arguments": json.dumps(c.args, ensure_ascii=False)}}
                        for c in m["calls"]]
                out.append(item)
            else:
                out.append({"role": "tool", "tool_call_id": m["call_id"], "content": m["result"]})
                pending_images.extend(m.get("images") or [])       # картинка идёт отдельным сообщением, но только ПОСЛЕ всех ответов инструментов
        flush_images()
        return out

    def body(self, model, system, history, tools, extras):
        body = {"model": model, "messages": self.messages(system, history), "stream": True}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        if extras:
            body.update(dict(self.service.extra))
            if "gpt-oss" in model or model.startswith("gpt-5"):
                body["reasoning_effort"] = "low"
        return body

    def stream(self, system, history, tools, cancel, reply: Reply):
        order = ([self.preferred] if self.preferred else []) + [m for m in self.models if m != self.preferred]
        first_error = None
        for model in order[:3]:
            for extras in (True, False):
                try:
                    yield from self._once(model, system, history, tools, cancel, reply, extras)
                    self.preferred = model
                    return
                except ApiError as e:
                    if reply.text or reply.calls:
                        raise
                    first_error = first_error or e
                    has_extras = bool(self.service.extra) or "gpt-oss" in model or model.startswith("gpt-5")
                    if e.status in (400, 422) and extras and has_extras:
                        continue
                    if model_unavailable(e):
                        log.warning("модель %s недоступна (HTTP %s)", model, e.status)
                        break
                    raise
        raise first_error or ProviderError("нет доступных моделей")

    def _once(self, model, system, history, tools, cancel, reply, extras):
        partial = {}
        with self.net.stream(self.net_name, "POST", f"{self.base}/chat/completions", headers=self.headers(),
                             json=self.body(model, system, history, tools, extras), cancel=cancel,
                             timeout=15, verify=self.verify) as (resp, route):
            reply.model, reply.route = model, route
            try:
                for event in iter_sse(resp):
                    if cancel.cancelled:
                        return
                    if event.get("error"):
                        raise ProviderError(str(event["error"]))
                    for choice in event.get("choices", [])[:1]:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            reply.text += delta["content"]
                            yield delta["content"]
                        for tc in delta.get("tool_calls") or []:
                            slot = partial.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn = tc.get("function") or {}
                            slot["name"] = fn.get("name") or slot["name"]
                            slot["args"] += fn.get("arguments") or ""
                        self.extra_delta(delta, partial, reply)
            except (httpx.HTTPError, httpx.StreamError) as e:
                if cancel.cancelled:
                    return
                raise NetError([(route, explain(e))]) from e
        for index in sorted(partial):
            slot = partial[index]
            if slot["name"]:
                reply.calls.append(ToolCall(slot["id"] or f"call_{uuid.uuid4().hex[:12]}", slot["name"],
                                            parse_args(slot["args"])))
        if not reply.text and not reply.calls and not cancel.cancelled:
            raise ProviderError("сервис вернул пустой ответ")

    def extra_delta(self, delta, partial, reply):
        pass
