"""First-run setup: the wizard behind `manage.py wukala init`.

Ported from `wukala/initwiz.py`. Probes the local Ollama server (loopback
first), lists the models it has, and writes wukala.config.json. Interactive by
default; --base-url/--model make it scriptable.

The only change from the original is in the words it prints: the commands it
tells the user to run are this build's (`manage.py wukala setup`,
`manage.py wukala_serve`), because `python3 -m wukala` does not exist here.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

DEFAULT_OLLAMA = "http://127.0.0.1:11434"


def normalize_base(url: str) -> str:
    """Root URL of the Ollama server, without a trailing /v1 or slash."""
    url = (url or "").strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]
    return url


def probe_ollama(base_url: str, timeout: float = 3.0) -> list[str]:
    """Model names from Ollama's /api/tags. Raises on unreachable server."""
    root = normalize_base(base_url)
    req = urllib.request.Request(f"{root}/api/tags")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]


def probe_openai(base_url: str, timeout: float = 3.0) -> list[str]:
    """Model names from an OpenAI-compatible `/v1/models`.

    Ollama is not the only local server: Magnitude, LM Studio, vLLM, llama.cpp's
    server and anything else that speaks the OpenAI API answer this instead of
    Ollama's `/api/tags`. Raises when nothing answers or the answer is not a
    model list.
    """
    root = normalize_base(base_url)
    req = urllib.request.Request(f"{root}/v1/models")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("no model list in the answer")
    names = []
    for row in rows:
        if isinstance(row, dict) and row.get("id"):
            names.append(str(row["id"]))
    return names


def build_config(base_url: str, model: str, backend: str | None = None) -> dict:
    """The config dict init writes: picked model as default for every role.

    The `pipeline` block is the full set of switches with their defaults, not
    a short list: a config file is the only place a person can see what can be
    turned off, so it has to list everything that can be.
    """
    from .config import DEFAULTS

    root = normalize_base(base_url)
    pipeline = json.loads(json.dumps(DEFAULTS["pipeline"]))
    pipeline.update(
        {
            "max_retries": 2,
            "request_timeout": None,
            "run_tests": False,
            "test_runner": "none",
            "allow_host_execution": False,
            "test_timeout": 300,
        }
    )
    endpoint = {"base_url": f"{root}/v1", "api_key": "ollama"}
    if backend:
        # a local server that is not Ollama must not be read as "load a GGUF
        # myself": loopback means direct unless the backend is spelled out
        endpoint["backend"] = backend
    return {
        "endpoint": endpoint,
        "models": {"default": model},
        "roles": {},
        "pipeline": pipeline,
    }


def write_config(
    path: Path,
    base_url: str,
    model: str,
    force: bool = False,
    backend: str | None = None,
) -> bool:
    """Write the config file. Returns False (writes nothing) if it exists
    and force is off.

    Written to a temp file and renamed over the target (same rule as the other
    sidecar files), so a crash or a full disk while --force overwrites the
    config can never leave a truncated file that breaks every later command.
    """
    if path.exists() and not force:
        return False
    text = json.dumps(build_config(base_url, model, backend=backend), ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    from .fsutil import replace_with_retry

    replace_with_retry(tmp, path)
    return True


def run_init(
    config_path: Path,
    base_url: str | None = None,
    model: str | None = None,
    force: bool = False,
    no_probe: bool = False,
    input_func=input,
    out=sys.stdout,
) -> int:
    p = lambda *a, **k: print(*a, **k, file=out)

    if config_path.exists() and not force:
        p(f"في ملف إعدادات موجود أصلاً: {config_path}")
        p("لو عايز تبدأ من الأول استخدم --force")
        return 1

    base_url = normalize_base(base_url or DEFAULT_OLLAMA)

    models: list[str] = []
    server = "ollama"
    if not no_probe:
        p(f"بجرّب أكلم سيرفر Ollama على {base_url} ...")
        try:
            models = probe_ollama(base_url)
        except Exception:
            # not Ollama: try the OpenAI-compatible surface before giving up,
            # so a local server like Magnitude, LM Studio or vLLM works too
            p("مش Ollama - بجرّب أي سيرفر متوافق مع OpenAI على نفس العنوان ...")
            try:
                models = probe_openai(base_url)
            except Exception:
                p("مقدرتش أوصل لسيرفر موديلات على العنوان ده.")
                p("لو Ollama: شغّله بـ: ollama serve")
                p("لو سيرفر تاني (Magnitude مثلاً): مرّره بـ --base-url")
                return 1
            server = "openai"
        if server == "openai":
            p("السيرفر ده متوافق مع OpenAI (مش Ollama) - هنستخدمه زي ما هو.")
        if models:
            p(f"لقيت {len(models)} موديل متاحين:")
            for i, name in enumerate(models, 1):
                p(f"  {i}. {name}")
        elif server == "ollama":
            p("Ollama شغال بس مفيش موديلات متسطبة. نزّل واحد مثلاً:")
            p("  ollama pull qwen2.5-coder:1.5b")

    if not model:
        if len(models) == 1:
            model = models[0]
            p(f"هستخدم الموديل الوحيد الموجود: {model}")
        elif models:
            if not sys.stdin.isatty():
                p("مرّر الموديل بـ --model (الوضع التفاعلي محتاج ترمينال)")
                return 1
            choice = input_func(f"اختار رقم الموديل [1-{len(models)}] (افتراضي 1): ").strip()
            if not choice:
                idx = 1
            else:
                # a typed non-number ("abc", "1,2") must not crash the wizard
                # with a ValueError traceback on the very first run
                try:
                    idx = int(choice)
                except ValueError:
                    p(f"«{choice[:20]}» مش رقم. اختار رقم من 1 لـ {len(models)}.")
                    return 1
            if idx < 1 or idx > len(models):
                p("رقم مش صح.")
                return 1
            model = models[idx - 1]
        else:
            if not sys.stdin.isatty():
                p("مرّر الموديل بـ --model")
                return 1
            model = input_func("اكتب اسم الموديل اللي هتستخدمه: ").strip()
            if not model:
                p("لازم تختار موديل.")
                return 1

    backend = "openai" if server == "openai" else None
    if not write_config(config_path, base_url, model, force=force, backend=backend):
        p(f"في ملف إعدادات موجود أصلاً: {config_path} (استخدم --force)")
        return 1

    p("")
    p(f"تمام ✅ كتبت الإعدادات في: {config_path}")
    p(f"  السيرفر: {normalize_base(base_url)}/v1")
    p(f"  الموديل الافتراضي لكل الأدوار: {model}")
    p("")
    p("خطوة التجهيز لمرة واحدة (مكتبات بايثون + تحميل الموديل):")
    p("  python3 manage.py wukala setup")
    if sys.stdin.isatty():
        answer = input_func("أشغّلها دلوقتي؟ [Y/n]: ").strip().lower()
        if answer in ("", "y", "yes", "ا", "أ", "نعم"):
            from wk_core.setupenv import run_setup

            run_setup(models=[model], out=lambda line: p(line))
    p("")
    p("جاهز تبدأ. جرّب:")
    p('  python3 manage.py wukala run "موقع لحجز مواعيد عيادة أسنان"')
    p("وفي ترمينال تاني:  python3 manage.py wukala serve")
    return 0
