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


def build_config(base_url: str, model: str) -> dict:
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
    return {
        "endpoint": {"base_url": f"{root}/v1", "api_key": "ollama"},
        "models": {"default": model},
        "roles": {},
        "pipeline": pipeline,
    }


def write_config(path: Path, base_url: str, model: str, force: bool = False) -> bool:
    """Write the config file. Returns False (writes nothing) if it exists
    and force is off.

    Written to a temp file and renamed over the target (same rule as the other
    sidecar files), so a crash or a full disk while --force overwrites the
    config can never leave a truncated file that breaks every later command.
    """
    if path.exists() and not force:
        return False
    text = json.dumps(build_config(base_url, model), ensure_ascii=False, indent=2) + "\n"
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
    if not no_probe:
        p(f"بجرّب أكلم سيرفر Ollama على {base_url} ...")
        try:
            models = probe_ollama(base_url)
        except Exception:
            p("مقدرتش أوصل لـ Ollama. اتأكد إنه شغال (شغّله بـ: ollama serve)")
            p("ولو السيرفر على عنوان تاني مرّره بـ --base-url")
            return 1
        if models:
            p(f"لقيت {len(models)} موديل متسطبين:")
            for i, name in enumerate(models, 1):
                p(f"  {i}. {name}")
        else:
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

    if not write_config(config_path, base_url, model, force=force):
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
