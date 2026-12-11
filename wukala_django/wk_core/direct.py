"""Direct GGUF backend: no model server in the middle.

Ported from `wukala/direct.py`. Ollama stores each model as a plain GGUF blob.
This client finds that blob (or takes a .gguf path) and runs it in-process
through llama-cpp-python, with every layer offloaded to the GPU when the build
supports it. Same chat() surface as OpenAICompatibleClient, so the pipeline,
roles and per-role model swapping are unchanged.

Direct is the default for a local endpoint; force with "endpoint": {"backend":
"direct"|"ollama"} or WUKALA_BACKEND. llama-cpp-python is an OPTIONAL install;
when it is missing (or the OS blocks its native library, which on Windows shows
up as OSError), make_client warns once and falls back to the Ollama endpoint, so
nothing breaks. The import is lazy: importing this module never touches
llama_cpp. Nothing here opens a network port or downloads anything.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import int_setting
from .llm import LLMError, OpenAICompatibleClient

Message = Dict[str, str]
_MODEL_MEDIA = "application/vnd.ollama.image.model"

_lock = threading.RLock()
_loaded: Dict[str, object] = {"key": None, "llm": None}


def ollama_models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def _manifest_paths(models_dir: Path):
    base = models_dir / "manifests"
    if not base.is_dir():
        return
    for p in base.rglob("*"):
        if p.is_file():
            yield p


def _name_of(models_dir: Path, manifest: Path) -> str:
    rel = manifest.relative_to(models_dir / "manifests").parts  # host/ns/model/tag
    if len(rel) >= 4:
        ns, model, tag = rel[-3], rel[-2], rel[-1]
        return f"{model}:{tag}" if ns == "library" else f"{ns}/{model}:{tag}"
    return "/".join(rel)


def _blob_of(models_dir: Path, manifest: Path) -> Optional[Path]:
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for layer in data.get("layers", []):
        if layer.get("mediaType") == _MODEL_MEDIA:
            blob = models_dir / "blobs" / str(layer.get("digest", "")).replace(":", "-")
            return blob if blob.is_file() else None
    return None


def list_ollama_models(models_dir: Optional[Path] = None) -> Dict[str, Path]:
    """{'qwen2.5-coder:1.5b': Path(blob)} for every model Ollama pulled."""
    models_dir = Path(models_dir) if models_dir else ollama_models_dir()
    out: Dict[str, Path] = {}
    for m in _manifest_paths(models_dir):
        blob = _blob_of(models_dir, m)
        if blob:
            out[_name_of(models_dir, m)] = blob
    return out


def resolve_model(name: str, models_dir: Optional[Path] = None) -> Path:
    """A .gguf path, or an Ollama model name (tag defaults to :latest)."""
    p = Path(name).expanduser()
    if name.lower().endswith(".gguf") and p.is_file():
        return p
    found = list_ollama_models(models_dir)
    for key in (name, name if ":" in name else name + ":latest"):
        if key in found:
            return found[key]
    raise LLMError(
        f"model '{name}' not found as GGUF (looked in {models_dir or ollama_models_dir()}). "
        "Pull it with Ollama once, or put a .gguf path in the config."
    )


class DirectClient:
    def __init__(self, models_dir=None, n_gpu_layers: int = -1, n_ctx: int = 8192):
        try:
            import llama_cpp  # noqa: F401
        except (ImportError, OSError) as exc:
            # not only "not installed" (ImportError) - Windows can also block
            # the native dll (OSError, e.g. an App Control policy). Either way
            # the answer is the same: fall back to the Ollama server, never
            # crash, never suggest weakening the policy.
            raise LLMError(
                "الوضع المباشر (GGUF) مش شغال على الجهاز ده: "
                f"{exc.__class__.__name__}. مكتبة llama-cpp مش متسطبة أو النظام "
                "رافض يحمّلها. الأداة هتكمل بسيرفر Ollama تلقائيًا، ولو عايز "
                "الوضع المباشر سطّب نسخة متوافقة: pip install -U llama-cpp-python"
            ) from exc
        self.models_dir = Path(models_dir) if models_dir else None
        self.n_gpu_layers = n_gpu_layers
        self.n_ctx = n_ctx
        self.usage_log: List[Dict[str, object]] = []

    def list_models(self) -> List[str]:
        return sorted(list_ollama_models(self.models_dir))

    def _get(self, model: str):
        path = resolve_model(model, self.models_dir)
        key = f"{path}|{self.n_gpu_layers}|{self.n_ctx}"
        if _loaded["key"] != key:
            from llama_cpp import Llama

            _loaded["llm"] = None  # free the previous model's VRAM first
            _loaded["llm"] = Llama(
                model_path=str(path), n_gpu_layers=self.n_gpu_layers,
                n_ctx=self.n_ctx, verbose=False,
            )
            _loaded["key"] = key
        return _loaded["llm"]

    def chat(
        self,
        model: str,
        messages: List[Message],
        temperature: float = 0.2,
        max_tokens: Optional[int] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        response_format: Optional[Dict[str, object]] = None,
    ) -> str:
        with _lock:  # one in-process model, one generation at a time
            llm = self._get(model)
            kwargs = {"messages": messages, "temperature": temperature}
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
            if response_format:
                kwargs["response_format"] = response_format
            if on_chunk:
                text = ""
                for part in llm.create_chat_completion(stream=True, **kwargs):
                    delta = part["choices"][0].get("delta", {}).get("content") or ""
                    if delta:
                        text += delta
                        on_chunk(text)
                self.usage_log.append(
                    {"model": model, "prompt_tokens": 0, "completion_tokens": len(text) // 4}
                )
                return text
            res = llm.create_chat_completion(**kwargs)
            usage = res.get("usage", {})
            self.usage_log.append({
                "model": model,
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
            })
            return res["choices"][0]["message"]["content"] or ""


def _is_loopback(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1", "")


def wants_direct(config) -> bool:
    """Direct is the default when the configured server is local.

    Explicit choice wins: WUKALA_BACKEND, else endpoint.backend
    ("direct" | "ollama"). A non-loopback base_url (a remote vLLM, say) means
    the user pointed at a real server, so we keep using it."""
    env = os.environ.get("WUKALA_BACKEND")
    explicit = (env or str(config.raw.get("endpoint", {}).get("backend", ""))).strip().lower()
    if explicit:
        return explicit == "direct"
    return _is_loopback(config.base_url)


_warned = set()


def make_client(config, timeout=None, warn=print):
    """Direct GGUF client when installed (default), else the Ollama endpoint;
    wrapped so roles whose model starts with remote: use the remote API."""
    from .remote import wrap

    return wrap(config, _make_local(config, timeout, warn), timeout)


def _make_local(config, timeout=None, warn=print):
    if wants_direct(config):
        ep = config.raw.get("endpoint", {})
        try:
            # int() on a hand-edited value ("auto", "8k", null) used to raise
            # out of make_client, so a run died before the pipeline started
            # even though Ollama would have worked. Bad numbers fall back to
            # the default.
            return DirectClient(
                models_dir=ep.get("models_dir"),
                n_gpu_layers=int_setting(ep, "n_gpu_layers", -1, minimum=-1),
                n_ctx=int_setting(ep, "n_ctx", 8192, minimum=1),
            )
        except LLMError as exc:
            if str(exc) not in _warned:
                _warned.add(str(exc))
                warn(f"الموديل المباشر مش شغال، رجعت لـ Ollama: {exc}")
    return OpenAICompatibleClient(
        config.base_url, api_key=config.api_key,
        timeout=timeout if timeout is not None else config.request_timeout,
    )
