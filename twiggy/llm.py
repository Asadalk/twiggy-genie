"""LLM client (Groq, OpenAI-compatible, streaming + tool calling) behind a tiny interface so the
agent can be tested with a scripted fake. Events yielded by `stream`:
  ("text", str)            a text delta
  ("tool_calls", [ {id,name,arguments(str)} ])   complete tool calls of this step
  ("usage", {prompt_tokens, completion_tokens})
"""
import asyncio
import json
import logging
from collections.abc import AsyncIterator

import httpx

from twiggy.config import settings

log = logging.getLogger("twiggy.llm")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class LLMError(Exception):
    pass


class GroqLLM:
    def __init__(self, model: str | None = None):
        self.model = model or settings.llm_model

    async def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[tuple]:
        models = [self.model] + ([settings.llm_fallback_model]
                                 if settings.llm_fallback_model != self.model else [])
        last_err = ""
        for model in models:
            for attempt in range(2):          # one quick retry per model for network blips
                emitted = False
                try:
                    async for ev in self._stream_one(model, messages, tools):
                        emitted = True
                        yield ev
                    return
                except _Retryable as e:       # rate limit / server error -> retry / fallback model
                    last_err = str(e)
                except httpx.TransportError as e:   # connect/read errors, dropped connections...
                    last_err = f"{model}: {type(e).__name__}"
                    if emitted:               # half a reply already went out: retrying would duplicate it
                        raise LLMError("The connection to the AI service dropped mid-reply") from e
                if attempt == 0:
                    await asyncio.sleep(0.5)
        log.error("LLM unavailable: %s", last_err)
        raise LLMError("The AI service is not available right now")

    async def _stream_one(self, model, messages, tools):
        body = {"model": model, "messages": messages, "tools": tools, "tool_choice": "auto",
                "temperature": 0.2, "max_tokens": 1200, "stream": True,
                "stream_options": {"include_usage": True}, "reasoning_effort": "low"}
        calls: dict[int, dict] = {}
        started = False
        async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10)) as http, http.stream(
                "POST", GROQ_URL, json=body,
                headers={"Authorization": f"Bearer {settings.groq_api_key}"}) as r:
            if r.status_code == 429 or r.status_code >= 500:
                raise _Retryable(f"{model}: HTTP {r.status_code}")
            if r.status_code != 200:
                log.error("LLM %s HTTP %s: %r", model, r.status_code, (await r.aread())[:300])   # may name our account
                raise LLMError("The AI service refused the request")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if chunk.get("usage"):
                    u = chunk["usage"]
                    yield "usage", {"model": model, "prompt_tokens": u.get("prompt_tokens", 0),
                                    "completion_tokens": u.get("completion_tokens", 0)}
                for ch in chunk.get("choices", []):
                    d = ch.get("delta", {})
                    if d.get("content"):
                        started = True
                        yield "text", d["content"]
                    for tc in d.get("tool_calls") or []:
                        started = True
                        cur = calls.setdefault(tc["index"], {"id": "", "name": "", "arguments": ""})
                        cur["id"] = tc.get("id") or cur["id"]
                        f = tc.get("function", {})
                        cur["name"] = f.get("name") or cur["name"]
                        cur["arguments"] += f.get("arguments") or ""
        if calls:
            yield "tool_calls", [calls[i] for i in sorted(calls)]
        elif not started:
            yield "text", ""


class _Retryable(Exception):
    pass
