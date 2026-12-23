"""Thin client for llama-server (ADR 0011 s.2): OpenAI-compatible chat with a JSON-Schema grammar,
/tokenize for exact token budgets, /v1/embeddings. No retries hidden in here: callers decide."""

import json
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

# EXPERIMENT (never merged): Alloma was trained with a marker token in place of every apostrophe.
# ASSISTANT_APOSTROPHE names it; ASSISTANT_APOSTROPHE_IN=0 leaves the prompt as it is.
MARK = os.environ.get("ASSISTANT_APOSTROPHE", "")
MARK_IN = MARK if os.environ.get("ASSISTANT_APOSTROPHE_IN", "1") == "1" else ""


def marked(text: str) -> str:
    return re.sub("['’‘ʻʼ`]", MARK_IN, text) if MARK_IN else text


class Unmark:
    """Turns the marker back into an apostrophe, also when it is split between two deltas."""

    def __init__(self) -> None:
        self.held = ""

    def feed(self, delta: str, *, last: bool = False) -> str:
        text = (self.held + delta).replace(MARK, "'") if MARK else delta
        self.held = ""
        if MARK and not last:
            for n in range(min(len(MARK) - 1, len(text)), 0, -1):
                if text.endswith(MARK[:n]):
                    text, self.held = text[:-n], text[-n:]
                    break
        return text


class LlmUnavailable(Exception):
    """The model server cannot be reached or answered with an error."""


@dataclass
class StreamEnd:
    """Last item of a chat stream: the full text and llama-server's own timings."""

    text: str
    finish_reason: str | None
    timings: dict[str, Any] = field(default_factory=dict)


class LlmClient:
    def __init__(self, base_url: str, *, timeout: float = 600) -> None:
        self.base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout, connect=5)

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as c:
                r = await c.post(self.base_url + path, json=body)
        except httpx.HTTPError as e:
            raise LlmUnavailable(f"{path}: {type(e).__name__}: {e}") from e
        if r.status_code != 200:
            raise LlmUnavailable(f"{path}: HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    async def health(self, wait_s: float = 5) -> bool:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(wait_s)) as c:
                r = await c.get(self.base_url + "/health")
        except httpx.HTTPError:
            return False
        return r.status_code == 200

    async def props(self) -> dict[str, Any]:
        """llama-server /props (model path, context size): recorded with every eval run."""
        async with httpx.AsyncClient(timeout=httpx.Timeout(10)) as c:
            r = await c.get(self.base_url + "/props")
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        return data

    async def count_tokens(self, text: str) -> int:
        """Exact token count with the served model's own tokenizer."""
        return len((await self._post("/tokenize", {"content": marked(text)}))["tokens"])

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One request per text: every input must fit the embedding model's window on its own."""
        out = []
        for t in texts:
            data = await self._post("/v1/embeddings", {"input": [t]})
            out.append([float(x) for x in data["data"][0]["embedding"]])
        return out

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        *,
        schema: dict[str, Any],
        max_tokens: int,
    ) -> AsyncIterator[str | StreamEnd]:
        """Yields content deltas, then one StreamEnd. The output is constrained by `schema`
        (llama-server turns it into a GBNF grammar); the prompt prefix is cached server-side."""
        body = {
            "messages": [m | {"content": marked(m["content"])} for m in messages],
            "max_tokens": max_tokens,
            "temperature": 0,
            "cache_prompt": True,
            "stream": True,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "step", "schema": schema},
            },
            # Qwen3.5: no hidden reasoning block (measured in the spike with thinking off).
            "chat_template_kwargs": {"enable_thinking": False},
        }
        parts: list[str] = []
        unmark = Unmark()
        finish: str | None = None
        timings: dict[str, Any] = {}
        try:
            async with (
                httpx.AsyncClient(timeout=self._timeout) as c,
                c.stream("POST", self.base_url + "/v1/chat/completions", json=body) as r,
            ):
                if r.status_code != 200:
                    raise LlmUnavailable(f"chat: HTTP {r.status_code}: {(await r.aread())[:300]!r}")
                async for line in r.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    d = json.loads(line[6:])
                    if d.get("timings"):
                        timings = d["timings"]
                    for ch in d.get("choices", []):
                        delta = unmark.feed(ch.get("delta", {}).get("content") or "")
                        if delta:
                            parts.append(delta)
                            yield delta
                        finish = ch.get("finish_reason") or finish
        except httpx.HTTPError as e:
            raise LlmUnavailable(f"chat: {type(e).__name__}: {e}") from e
        if rest := unmark.feed("", last=True):
            parts.append(rest)
            yield rest
        yield StreamEnd("".join(parts), finish, timings)
