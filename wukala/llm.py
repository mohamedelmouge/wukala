"""LLM access.

Two interchangeable clients, both exposing chat(model, messages, ...) -> str:

- OpenAICompatibleClient: talks to any OpenAI-compatible /chat/completions
  endpoint (Ollama's default on :11434/v1, vLLM, llama.cpp server, LM Studio)
  using only urllib, so nothing needs installing on the model machine or
  the machine running wukala.
- MockLLM: deterministic offline client used by the test-suite and by
  `wukala run --provider mock` so the whole pipeline can be exercised on
  any machine with no GPU at all.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional

Message = Dict[str, str]


class LLMError(RuntimeError):
    pass


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "ollama",
        timeout: Optional[int] = None,
        max_retries: int = 3,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.usage_log: List[Dict[str, object]] = []

    def chat(
        self,
        model: str,
        messages: List[Message],
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        response_format: Optional[Dict[str, object]] = None,
    ) -> str:
        payload: Dict[str, object] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": bool(on_chunk),
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if response_format:
            payload["response_format"] = response_format
        if on_chunk:
            try:
                streamed = self._chat_stream(payload, model, messages, on_chunk)
                if streamed:
                    return streamed
            except Exception:
                pass  # server cannot stream: fall through to a plain request
            payload["stream"] = False
        req = self._chat_request(payload)
        try:
            body = self._post_with_retry(req, model)
        except LLMError:
            if not response_format:
                raise
            # Older model servers reject response_format: retry the same
            # call without it and let the classic parser handle prose.
            payload.pop("response_format", None)
            body = self._post_with_retry(self._chat_request(payload), model)
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"unexpected response from model server: {body!r}") from exc
        usage = body.get("usage") or {}
        prompt_text = " ".join(m.get("content", "") for m in messages)
        self.usage_log.append(
            {
                "model": model,
                "prompt_tokens": int(usage.get("prompt_tokens") or len(prompt_text) // 4),
                "completion_tokens": int(
                    usage.get("completion_tokens") or len(content) // 4
                ),
            }
        )
        return content

    def _chat_request(self, payload: Dict[str, object]) -> urllib.request.Request:
        return urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )

    def _post_with_retry(
        self, req: urllib.request.Request, model: str = ""
    ) -> Dict[str, object]:
        """POST with retry on transient failures only.

        Retried: connection errors, timeouts, HTTP 429 and 5xx.
        Not retried: HTTP 4xx (a request problem retrying cannot fix).
        """
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429 or exc.code >= 500:
                    last_exc = LLMError(
                        f"model server at {self.base_url} answered HTTP {exc.code} "
                        f"(attempt {attempt + 1}/{self.max_retries})"
                    )
                elif exc.code == 404:
                    # Ollama answers 404 when the model name is not pulled.
                    # Name the model and the fix so the run page is the
                    # manual, not a dead end (M136).
                    raise LLMError(
                        f"model '{model}' is not on the server at {self.base_url} "
                        f"(HTTP 404) - pull it with `ollama pull {model}` or point "
                        "the tool at a pulled name with `wukala init --model NAME --force`"
                    ) from exc
                else:
                    raise LLMError(
                        f"model server at {self.base_url} refused the request "
                        f"(HTTP {exc.code}); retrying will not help"
                    ) from exc
            except urllib.error.URLError as exc:
                last_exc = LLMError(
                    f"cannot reach model server at {self.base_url}: {exc} "
                    f"(attempt {attempt + 1}/{self.max_retries}). "
                    "Is Ollama (or vLLM) running and reachable over the network?"
                )
            except (TimeoutError, ConnectionError) as exc:
                # A read timeout raises plain TimeoutError on CPython 3.10+,
                # and a server that drops the socket raises ConnectionError:
                # neither is a URLError, so both escaped the retry loop before
                # (M92: the worker thread died with a bare traceback).
                if isinstance(exc, TimeoutError):
                    hint = (
                        "The model did not answer in time; raise "
                        "pipeline.request_timeout in wukala.config.json "
                        "(or set it to null for no limit) and resume the run."
                    )
                else:
                    hint = "The model server dropped the connection."
                last_exc = LLMError(
                    f"model server at {self.base_url} failed "
                    f"(attempt {attempt + 1}/{self.max_retries}): {exc}. {hint}"
                )
            if attempt + 1 < self.max_retries:
                time.sleep(min(2 * (2 ** attempt), 10))
        raise last_exc  # type: ignore[misc]

    def _chat_stream(
        self,
        payload: Dict[str, object],
        model: str,
        messages: List[Message],
        on_chunk: Callable[[str], None],
    ) -> str:
        """One SSE streaming request. Returns "" when the server did not stream."""
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "text/event-stream",
            },
            method="POST",
        )
        parts: List[str] = []
        last_push = 0.0
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            while True:
                line = resp.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                delta = ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content")
                if delta:
                    parts.append(delta)
                    now = time.time()
                    if now - last_push > 0.25:
                        last_push = now
                        on_chunk("".join(parts))
        content = "".join(parts)
        if content:
            on_chunk(content)
            prompt_text = " ".join(m.get("content", "") for m in messages)
            self.usage_log.append(
                {
                    "model": model,
                    "prompt_tokens": len(prompt_text) // 4,
                    "completion_tokens": len(content) // 4,
                }
            )
        return content

    def list_models(self) -> List[str]:
        req = urllib.request.Request(self.base_url + "/models", method="GET")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise LLMError(f"cannot reach model server at {self.base_url}: {exc}") from exc
        return [m.get("id", "") for m in body.get("data", [])]


class MockLLM:
    """Offline stand-in. Deterministic so tests and demos are reproducible."""

    def __init__(self, responder: Optional[Callable[[str, List[Message]], str]] = None):
        self.responder = responder or self._default_response
        self.calls: List[Dict[str, object]] = []
        self.usage_log: List[Dict[str, object]] = []

    def chat(
        self,
        model: str,
        messages: List[Message],
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        response_format: Optional[Dict[str, object]] = None,
    ) -> str:
        self.calls.append(
            {
                "model": model,
                "messages": messages,
                "response_format": response_format,
            }
        )
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        out = self.responder(system, messages)
        if on_chunk:
            step = max(1, len(out) // 6)
            for i in range(step, len(out) + step, step):
                on_chunk(out[:i])
        prompt_text = " ".join(m.get("content", "") for m in messages)
        self.usage_log.append(
            {
                "model": model,
                "prompt_tokens": len(prompt_text) // 4,
                "completion_tokens": len(out) // 4,
            }
        )
        return out

    @staticmethod
    def _default_response(system: str, messages: List[Message]) -> str:
        import re

        m = re.search(r"Role key:\s*(\w+)", system)
        tag = m.group(1) if m else "agent"
        if tag == "dev":
            return (
                "Here is the implementation.\n\n"
                "```path:main.py\n"
                "def main():\n"
                "    print('hello from wukala')\n\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
                "```\n"
            )
        if tag == "qa":
            return (
                "```path:tests/test_main.py\n"
                "def test_placeholder():\n"
                "    assert True\n"
                "```\n\nVerdict: PASS"
            )
        if tag == "reviewer":
            return "Review complete.\n\nVerdict: APPROVED"
        if tag == "devops":
            return (
                "```path:README.md\n"
                "# deliverable\n\n"
                "Built by the wukala mock team. Run: `python main.py`\n"
                "```\n"
            )
        return f"[{tag}] mock deliverable based on the provided context."
