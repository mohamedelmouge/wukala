"""Environment setup: install once, then everything just runs.

Ported from `wukala/setupenv.py`. Two kinds of requirements, two files:
- requirements.txt   - Python libraries (Django), installed with pip.
- this module        - non-pip pieces: the Ollama server and the models the
                       config uses, plus a friendly check of what is missing.

`manage.py wukala setup` runs the whole thing as one step. `wukala init` points
at it after writing the config. Nothing here runs silently on its own: every
step is printed before it runs.

One difference from the original, and it is a real parity gap: the direct-GGUF
backend (llama-cpp-python) is not ported, so this build does not install it.
The step says so and carries on with Ollama; PORTING.md tracks it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

# the Django project's own requirements file
REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements.txt"

# models suggested when the config names none (small enough for a laptop)
DEFAULT_MODELS = ["qwen2.5-coder:1.5b"]


def pip_command() -> List[str]:
    """The pip install command for the Python requirements."""
    return [sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)]


def ollama_available() -> bool:
    return shutil.which("ollama") is not None


def configured_models(config: Optional[dict] = None) -> List[str]:
    """Models the config needs: default + every per-role override + fallbacks."""
    if not config:
        return list(DEFAULT_MODELS)
    models = config.get("models", {}) or {}
    names = {m for m in models.values() if isinstance(m, str) and m}
    for chain in (config.get("fallbacks", {}) or {}).values():
        if isinstance(chain, list):
            names.update(m for m in chain if isinstance(m, str) and m)
    # remote: models live at the provider, there is nothing to pull
    names = {n for n in names if not n.startswith("remote:")}
    return sorted(names) or list(DEFAULT_MODELS)


def run_setup(
    models: Optional[List[str]] = None,
    install_python_libs: bool = True,
    pull_models: bool = True,
    install_direct: bool = True,
    runner: Callable = subprocess.run,
    out: Callable[[str], None] = print,
    confirm: Optional[Callable[[List[str]], bool]] = None,
) -> Dict[str, str]:
    """Run the setup steps in order; returns {step: status}. Never raises:
    every failure becomes an Arabic status line the user can act on."""
    results: Dict[str, str] = {}

    if install_python_libs:
        if not REQUIREMENTS.exists():
            results["python-libs"] = "ملف requirements.txt مش موجود"
            out("❌ ملف requirements.txt مش موجود جنب الأداة")
        else:
            cmd = pip_command()
            out("📦 بتثبيت مكتبات بايثون (Django): " + " ".join(cmd))
            proc = runner(cmd, capture_output=True, text=True)
            if proc.returncode == 0:
                results["python-libs"] = "اتثبتت"
                out("✅ مكتبات بايثون جاهزة")
            else:
                results["python-libs"] = "فشل التثبيت"
                out("❌ تثبيت المكتبات فشل - جرّب يدوي: " + " ".join(cmd))
                tail = (proc.stderr or "").strip().splitlines()
                if tail:
                    out("   آخر سطر من الخطأ: " + tail[-1][:200])

    if install_direct:
        # the direct GGUF backend is not ported; installing llama-cpp-python
        # here would ship a dependency nothing uses
        results["direct"] = "اتخطّى (الوضع المباشر لسه ما اتنقلش)"
        out("ℹ️  الوضع المباشر (GGUF) لسه ما اتنقلش لنسخة Django — الأداة بتشتغل على Ollama.")

    if pull_models:
        wanted = models or DEFAULT_MODELS
        if not ollama_available():
            results["ollama"] = "مش متسطب"
            out("ℹ️  Ollama مش متسطب على الجهاز ده.")
            out("   نزّله من https://ollama.com/download وبعدين شغّل: ollama serve")
            out("   وبعدها نزّل الموديلات: " + " ; ".join(f"ollama pull {m}" for m in wanted))
        elif confirm is not None and not confirm(wanted):
            # setup asks before downloading: an unannounced multi-GB pull is a
            # nasty surprise. Declining is a clean skip, never a failure
            results["models"] = "اتخطّى باختيارك"
            out("⏭️  اتخطّى تحميل الموديلات باختيارك.")
            out("   لو عندك موديل متسطب أصلاً وصّله بـ: python3 manage.py wukala init")
            out("   أو نزّل واحد بنفسك: " + " ; ".join(f"ollama pull {m}" for m in wanted))
        else:
            for name in wanted:
                out(f"🧠 بتحميل الموديل {name} (أول مرة ممكن تاخد وقت)...")
                proc = runner(["ollama", "pull", name], capture_output=True, text=True)
                if proc.returncode == 0:
                    results[f"model:{name}"] = "اتحمّل"
                    out(f"✅ الموديل {name} جاهز")
                else:
                    results[f"model:{name}"] = "فشل التحميل"
                    out(f"❌ تحميل {name} فشل - جرّب يدوي: ollama pull {name}")

    if not results:
        out("مفيش خطوات مطلوبة.")
    ok = all(
        "فشل" not in v and "مش متسطب" not in v and "مش موجود" not in v
        for v in results.values()
    )
    out("")
    out(
        "✅ البيئة جاهزة - جرّب: python3 manage.py wukala serve"
        if ok
        else "⚠️  في خطوات لسه محتاجة تدخّل منك (فوق)."
    )
    return results
