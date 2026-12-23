"""Gemini: нативный REST, streamGenerateContent (SSE)."""
import logging
import uuid

import httpx

from core.net import ApiError, NetError, explain
from .base import ProviderError, Reply, ToolCall, iter_sse, model_unavailable

log = logging.getLogger("gemini")


class Gemini:
    def __init__(self, net, service, key, model="", base="", mode="smart"):
        self.net, self.service, self.key, self.mode = net, service, key, mode
        self.base = (base or service.base).rstrip("/")
        self.models = [model] if model else []
        self.models += [m for m in service.chain(mode) if m not in self.models]
        self.preferred = None

    def headers(self):
        return {"x-goog-api-key": self.key}

    def warm(self):
        self.net.request("gemini", "GET", f"{self.base}/models?pageSize=1", headers=self.headers(), timeout=6)

    @staticmethod
    def contents(history):
        out = []
        for m in history:
            if m["role"] == "user":
                out.append({"role": "user", "parts": [{"text": m["text"]}]})
            elif m["role"] == "assistant":
                parts = m.get("raw")
                if not parts:
                    parts = ([{"text": m["text"]}] if m.get("text") else [])
                    for i, c in enumerate(m.get("calls", [])):
                        part = {"functionCall": {"name": c.name, "args": c.args}}
                        if i == 0:
                            part["thoughtSignature"] = "skip_thought_signature_validator"
                        parts.append(part)
                if parts:
                    out.append({"role": "model", "parts": parts})
            else:
                part = {"functionResponse": {"name": m["name"], "response": {"result": m["result"]}}}
                if m.get("call_id") and not m["call_id"].startswith("local-"):
                    part["functionResponse"]["id"] = m["call_id"]
                # ответы на параллельные вызовы должны идти одним сообщением
                if out and out[-1]["role"] == "user" and "functionResponse" in out[-1]["parts"][0]:
                    out[-1]["parts"].append(part)
                else:
                    out.append({"role": "user", "parts": [part]})
                for image in m.get("images") or []:                # снимок экрана идёт в том же сообщении, что и ответ инструмента
                    out[-1]["parts"].append({"inline_data": {"mime_type": "image/jpeg", "data": image}})
        return out

    def thinking(self, model):
        """gemini-3.8-flash не умеет minimal (только low и выше); лёгкие модели умеют."""
        if "2.5" in model:
            return {"thinkingBudget": 0}
        if "lite" in model and self.mode == "fast":
            return {"thinkingLevel": "minimal"}
        return {"thinkingLevel": "low"}

    def body(self, model, system, history, tools, with_thinking):
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": self.contents(history),
                "generationConfig": {"maxOutputTokens": 16384}}
        if with_thinking:
            body["generationConfig"]["thinkingConfig"] = self.thinking(model)
        if tools:
            body["tools"] = [{"functionDeclarations": tools}]
        return body

    def stream(self, system, history, tools, cancel, reply: Reply):
        """Генератор кусочков текста; reply заполняется по ходу."""
        order = ([self.preferred] if self.preferred else []) + [m for m in self.models if m != self.preferred]
        first_error = None
        for model in order[:4]:
            for with_thinking in (True, False):
                try:
                    yield from self._once(model, system, history, tools, cancel, reply, with_thinking)
                    self.preferred = model
                    return
                except ApiError as e:
                    if reply.text or reply.calls:
                        raise
                    first_error = first_error or e
                    if e.status == 400 and with_thinking and "thinking" in e.body.lower():
                        continue
                    if model_unavailable(e):
                        log.warning("модель %s недоступна (HTTP %s), пробую запасную", model, e.status)
                        break
                    raise
        raise first_error or ProviderError("нет доступных моделей Gemini")

    def _once(self, model, system, history, tools, cancel, reply, with_thinking):
        url = f"{self.base}/models/{model}:streamGenerateContent?alt=sse"
        parts, finished = [], ""
        with self.net.stream("gemini", "POST", url, headers=self.headers(), cancel=cancel, timeout=15,
                             json=self.body(model, system, history, tools, with_thinking)) as (resp, route):
            reply.model, reply.route = model, route
            try:
                for event in iter_sse(resp):
                    if cancel.cancelled:
                        return
                    if "error" in event:
                        raise ProviderError(str(event["error"].get("message", event["error"])))
                    block = event.get("promptFeedback", {}).get("blockReason")
                    if block:
                        raise ProviderError(f"Gemini отклонил запрос: {block}")
                    for cand in event.get("candidates", [])[:1]:
                        finished = cand.get("finishReason") or finished
                        for part in cand.get("content", {}).get("parts", []):
                            parts.append(part)       # вместе с thoughtSignature
                            if "functionCall" in part:
                                fc = part["functionCall"]
                                reply.calls.append(ToolCall(fc.get("id") or f"local-{uuid.uuid4().hex[:8]}",
                                                            fc.get("name", ""), fc.get("args") or {}))
                            elif part.get("text") and not part.get("thought"):
                                reply.text += part["text"]
                                yield part["text"]
            except (httpx.HTTPError, httpx.StreamError) as e:
                if cancel.cancelled:
                    return
                raise NetError([(route, explain(e))]) from e
        reply.raw = parts
        if not reply.text and not reply.calls and not cancel.cancelled:
            if finished in ("SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "IMAGE_SAFETY"):
                raise ProviderError("Gemini отказался отвечать: сработал его фильтр. Переформулируй просьбу")      # повтор не поможет
            raise ProviderError(f"Gemini вернул пустой ответ ({finished or 'без причины'})")
