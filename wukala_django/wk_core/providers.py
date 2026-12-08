"""Hosted model providers alongside the local endpoint (NVIDIA NIM first).

Local Ollama stays the default and nothing here changes it. A role only
leaves the machine when its model is written as  <provider>:<model>  and the
provider is configured:

    {
      "providers": {
        "nvidia": {"base_url": "https://integrate.api.nvidia.com/v1",
                   "api_key_env": "NVIDIA_API_KEY", "rpm": 40, "timeout": 180}
      },
      "models": {"nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b",
                 "default": "qwen2.5-coder:1.5b"},
      "roles": {"architect": {"model": "nemotron"}}
    }

The API key never lives in the config: only the NAME of the environment
variable does, the key is read at call time, is never stored on the client,
and never appears in an error message or a log line.

A hosted provider is behind the same explicit consent the remote provider
already uses (`"remote": {"consent": true}`, or `manage.py wukala_provider
enable`): using one sends that role's prompts to a third party.

Free tiers are small (NVIDIA NIM allows roughly 40 requests a minute), so a
provider client spaces its requests with a sliding-window limiter, honours
Retry-After on HTTP 429, retries transient failures with backoff, and raises
an LLMError that says which of the two happened.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from typing import Callable, Dict, List, Optional, Tuple

from wk_core import remote
from wk_core.llm import LLMError, Message, OpenAICompatibleClient

# The built-in providers. Everything here can be overridden (or extended)
# from the config's "providers" section.
BUILTIN: Dict[str, Dict[str, object]] = {
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key_env": "NVIDIA_API_KEY",
        "rpm": 40,
        "timeout": 180,
        "label": "NVIDIA NIM (build.nvidia.com)",
    },
}

NO_CONSENT_MSG = (
    "المزوّد الخارجي مش مفعّل بموافقتك. شغّل: python3 manage.py wukala_provider enable "
    "واقرا التحذير ووافق، أو حط \"remote\": {\"consent\": true} في ملف الإعدادات."
)


def provider_table(config) -> Dict[str, Dict[str, object]]:
    """Built-in providers merged with whatever the config adds or overrides."""
    table: Dict[str, Dict[str, object]] = {
        name: dict(cfg) for name, cfg in BUILTIN.items()
    }
    raw = config.raw.get("providers") or {}
    if not isinstance(raw, dict):
        return table
    for name, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue  # a hand-edited "providers": {"nvidia": "yes"} changes nothing
        merged = dict(table.get(name, {}))
        merged.update(cfg)
        table[str(name)] = merged
    return table


def split_model(model: str, table: Dict[str, Dict[str, object]]) -> Tuple[str, str]:
    """("<provider>", "model") when the name carries a known provider prefix.

    Ollama model names contain a colon too (qwen2.5-coder:1.5b), so a prefix
    only counts when the part before the colon is a configured provider."""
    text = str(model or "")
    if ":" in text:
        head, rest = text.split(":", 1)
        if head in table and rest.strip():
            return head, rest.strip()
    return "", text


class RateLimiter:
    """Sliding-window limiter: at most `rpm` requests in any 60 seconds."""

    def __init__(
        self,
        rpm: int,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        try:
            self.rpm = max(int(rpm), 0)
        except (TypeError, ValueError):
            self.rpm = 0
        self._clock = clock
        self._sleep = sleep
        self._stamps: deque = deque()
        self._lock = threading.Lock()

    def wait(self) -> float:
        """Sleep only as long as the window requires. Returns seconds slept."""
        if self.rpm <= 0:
            return 0.0
        slept = 0.0
        with self._lock:
            now = self._clock()
            while self._stamps and now - self._stamps[0] >= 60:
                self._stamps.popleft()
            if len(self._stamps) >= self.rpm:
                delay = 60 - (now - self._stamps[0])
                if delay > 0:
                    self._sleep(delay)
                    slept = delay
                now = self._clock()
                while self._stamps and now - self._stamps[0] >= 60:
                    self._stamps.popleft()
            self._stamps.append(self._clock())
        return slept


class ProviderClient(OpenAICompatibleClient):
    """OpenAI-compatible client for one hosted provider."""

    def __init__(
        self,
        name: str,
        base_url: str,
        key_env: str,
        rpm: int = 40,
        timeout: Optional[int] = None,
        max_retries: int = 3,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not str(base_url or "").strip():
            raise LLMError(f"{name}: مفيش base_url للمزوّد في الإعدادات.")
        if not remote._https_or_loopback(str(base_url)):
            raise LLMError(
                f"{name}.base_url لازم يبقى https (المفتاح مش هيتبعت على http)."
            )
        self.name = name
        self._key_env = str(key_env or "").strip() or f"{name.upper()}_API_KEY"
        self._sleep = sleep
        self._clock = clock
        self.limiter = RateLimiter(rpm, clock=clock, sleep=sleep)
        super().__init__(str(base_url), api_key="", timeout=timeout, max_retries=max_retries)

    @property
    def api_key(self) -> str:
        import os

        value = os.environ.get(self._key_env, "")
        if not value:
            raise LLMError(
                f"مفتاح {self.name} مش موجود: حط المفتاح في متغير البيئة "
                f"{self._key_env} على جهازك (مش في ملف الإعدادات ومش في الشات)."
            )
        return value

    @api_key.setter
    def api_key(self, _value) -> None:  # never keep a key on the object
        return

    def _retry_after_seconds(self, exc: urllib.error.HTTPError) -> float:
        raw = ""
        try:
            raw = str((exc.headers or {}).get("Retry-After", "") or "")
        except (AttributeError, TypeError):
            raw = ""
        try:
            return max(0.0, min(float(raw), 30.0))
        except (TypeError, ValueError):
            return 0.0

    def _chat_stream(self, payload, model, messages, on_chunk):
        """Streaming requests count against the same rate limit."""
        self.limiter.wait()
        return super()._chat_stream(payload, model, messages, on_chunk)

    def _post_with_retry(
        self, req: urllib.request.Request, model: str = ""
    ) -> Dict[str, object]:
        """POST with rate limiting, Retry-After handling and clear errors."""
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            self.limiter.wait()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise LLMError(
                        f"{self.name}: المفتاح مرفوض (HTTP {exc.code}). اتأكد إن المفتاح في "
                        f"متغير البيئة {self._key_env} صح وإنه لسه شغال."
                    ) from exc
                if exc.code == 404:
                    raise LLMError(
                        f"{self.name}: الموديل '{model}' مش موجود على {self.base_url} "
                        f"(HTTP 404) - راجع اسم الموديل في صفحة المزوّد."
                    ) from exc
                if exc.code == 429:
                    last_exc = LLMError(
                        f"{self.name}: حد الطلبات أو الحصة خلص (HTTP 429) بعد "
                        f"{attempt + 1} محاولة - قلل عدد الوكلاء اللي على المزوّد ده "
                        "أو استنى دقيقة وجرب تاني."
                    )
                    wait = self._retry_after_seconds(exc)
                    if wait:
                        self._sleep(wait)
                elif exc.code >= 500:
                    last_exc = LLMError(
                        f"{self.name}: الخدمة عندها مشكلة (HTTP {exc.code}) - محاولة "
                        f"{attempt + 1}/{self.max_retries}"
                    )
                else:
                    raise LLMError(
                        f"{self.name}: الخدمة رفضت الطلب (HTTP {exc.code})؛ إعادة المحاولة "
                        "مش هتفرق - راجع الإعدادات أو الموديل."
                    ) from exc
            except urllib.error.URLError as exc:
                last_exc = LLMError(
                    f"مش قادر أوصل لـ {self.name} على {self.base_url}: {exc} "
                    f"(محاولة {attempt + 1}/{self.max_retries})."
                )
            except (TimeoutError, ConnectionError) as exc:
                last_exc = LLMError(
                    f"{self.name} ما ردّش في الوقت ({self.timeout} ثانية) أو قطع الاتصال "
                    f"(محاولة {attempt + 1}/{self.max_retries}): {exc}"
                )
            if attempt + 1 < self.max_retries:
                self._sleep(min(2 * (2 ** attempt), 10))
        raise last_exc  # type: ignore[misc]


class ProviderRouter:
    """Local client by default; <provider>:<model> goes to that provider."""

    def __init__(
        self,
        config,
        local,
        table: Optional[Dict[str, Dict[str, object]]] = None,
        factories: Optional[Dict[str, Callable[[], object]]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self.local = local
        self.table = table if table is not None else provider_table(config)
        self._factories = dict(factories or {})
        self._clients: Dict[str, object] = {}
        self._clock = clock
        self._sleep = sleep
        self.usage_log: List[Dict[str, object]] = getattr(local, "usage_log", [])
        if hasattr(local, "usage_log"):
            local.usage_log = self.usage_log

    # -- consent ---------------------------------------------------------
    def consented(self) -> bool:
        return remote.has_consent(self.config)

    def _require_consent(self, name: str) -> None:
        if not self.consented():
            raise LLMError(f"{NO_CONSENT_MSG} (المزوّد: {name})")

    # -- clients ---------------------------------------------------------
    def client_for(self, name: str):
        if name in self._clients:
            return self._clients[name]
        factory = self._factories.get(name)
        if factory is not None:
            client = factory()
        else:
            cfg = self.table[name]
            client = ProviderClient(
                name,
                str(cfg.get("base_url") or ""),
                str(cfg.get("api_key_env") or ""),
                rpm=cfg.get("rpm", 40),  # type: ignore[arg-type]
                timeout=cfg.get("timeout", self.config.request_timeout),  # type: ignore[arg-type]
                max_retries=self.config.max_retries + 1,
                clock=self._clock,
                sleep=self._sleep,
            )
        if hasattr(client, "usage_log"):
            client.usage_log = self.usage_log  # type: ignore[attr-defined]
        self._clients[name] = client
        return client

    def _remote_client(self):
        cfg = remote.remote_cfg(self.config)
        if "remote" not in self._clients:
            client = remote.RemoteClient(
                str(cfg.get("base_url")),
                remote.key_env_name(cfg),
                timeout=self.config.request_timeout,
            )
            client.usage_log = self.usage_log
            self._clients["remote"] = client
        return self._clients["remote"]

    # -- the client interface --------------------------------------------
    def chat(self, model: str, messages: List[Message], *args, **kwargs) -> str:
        name, bare = split_model(model, self.table)
        if name:
            self._require_consent(name)
            return self.client_for(name).chat(bare, messages, *args, **kwargs)  # type: ignore[attr-defined]
        if remote.is_remote(model):
            if not self.consented():
                raise LLMError(remote.CONSENT_MSG)
            return self._remote_client().chat(remote.strip(model), messages, *args, **kwargs)
        return self.local.chat(model, messages, *args, **kwargs)

    def list_models(self) -> List[str]:
        return self.local.list_models()

    def __getattr__(self, name):  # anything else is the local client's
        return getattr(self.local, name)


def build_router(config, local):
    """Wrap the local client only when the config actually names a provider."""
    if not config.raw.get("providers") and not remote.remote_cfg(config).get("base_url"):
        return local
    return ProviderRouter(config, local)


def provider_lines(config, roles) -> List[str]:
    """Arabic doctor lines for the configured providers ([] when none)."""
    table = provider_table(config)
    configured = config.raw.get("providers")
    if not configured and not remote.remote_cfg(config).get("base_url"):
        return []
    lines: List[str] = []
    if not remote.has_consent(config):
        lines.append("PROVIDERS: مفيش موافقة على المزوّدين الخارجيين - شغّل wukala_provider enable.")
    import os

    for name in sorted(table):
        cfg = table[name]
        env = str(cfg.get("api_key_env") or "")
        used = [
            r.key
            for r in roles
            if any(
                split_model(n, table)[0] == name
                for n in [config.model_for(r.key)] + list(config.fallbacks_for(r.key))
            )
        ]
        lines.append(
            f"PROVIDERS: {name} -> {cfg.get('base_url')} | مفتاح {env}: "
            + ("موجود" if env and os.environ.get(env) else "مش موجود")
            + f" | حد الطلبات: {cfg.get('rpm', 40)}/دقيقة"
            + (" | أدوار: " + ", ".join(used) if used else " | مفيش دور بيستخدمه")
        )
    return lines
