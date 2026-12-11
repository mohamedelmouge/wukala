"""Environment setup: install once, then everything just runs.

Ported from `wukala/setupenv.py`. Two kinds of requirements, two files:
- requirements.txt   - Python libraries (Django), installed with pip.
- this module        - non-pip pieces: the Ollama server and the models the
                       config uses, plus a friendly check of what is missing.

`manage.py wukala setup` runs the whole thing as one step. `wukala init` points
at it after writing the config. Nothing here runs silently on its own: every
step is printed before it runs.

The direct-GGUF backend (llama-cpp-python) is an optional extra: setup installs
it when it can, and when it cannot - no wheel for this Python, or a Windows
policy that blocks the dll - it says so in Arabic and Ollama carries on. Nothing
here ever fails the whole setup over it.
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


CUDA_TAGS = [(11, 8, "cu118"), (12, 1, "cu121"), (12, 2, "cu122"), (12, 3, "cu123"),
             (12, 4, "cu124"), (12, 5, "cu125"), (13, 0, "cu130"), (13, 2, "cu132")]
WHEEL_INDEX = "https://abetlen.github.io/llama-cpp-python/whl/"


def cuda_tag(nvidia_smi_text: str) -> str:
    """Wheel index tag for the driver's CUDA version ('cpu' when none/unknown).
    Takes the newest published tag that is <= the driver's CUDA version."""
    import re

    m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", nvidia_smi_text or "")
    if not m:
        return "cpu"
    have = (int(m.group(1)), int(m.group(2)))
    best = "cpu"
    for major, minor, tag in CUDA_TAGS:
        if (major, minor) <= have:
            best = tag
    return best


def llama_cpp_command(tag: str) -> List[str]:
    """pip command for a prebuilt llama-cpp-python wheel (no compiler needed)."""
    return [sys.executable, "-m", "pip", "install", "llama-cpp-python",
            "--prefer-binary", "--extra-index-url", WHEEL_INDEX + tag]


def detect_cuda_tag(runner: Callable = subprocess.run) -> str:
    if shutil.which("nvidia-smi") is None:
        return "cpu"
    try:
        proc = runner(["nvidia-smi"], capture_output=True, text=True, timeout=20)
        return cuda_tag(proc.stdout or "")
    except Exception:
        return "cpu"


def llama_cpp_installed() -> bool:
    import importlib.util

    return importlib.util.find_spec("llama_cpp") is not None


def llama_cpp_loadable() -> bool:
    """True only when the package AND its native library actually load.

    find_spec() alone lies on a machine where the wheel is installed but the OS
    refuses the dll (e.g. a Windows App Control policy, WinError 4551): setup
    would then claim the direct model is ready while every run falls back to
    Ollama. Importing here is the same check DirectClient does."""
    try:
        import llama_cpp  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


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
        if llama_cpp_installed():
            if llama_cpp_loadable():
                results["direct"] = "متسطب"
                out("✅ llama-cpp-python متسطب أصلا (الموديل المباشر جاهز)")
            else:
                # installed but the native library will not load (a system
                # policy can block the dll; reinstalling the same wheel will not
                # change that). Never claim it is ready, never suggest weakening
                # the policy - Ollama carries on.
                results["direct"] = "متسطب بس مش بيشتغل (هيرجع لـ Ollama)"
                out("⚠️  llama-cpp-python متسطب بس النظام رافض يشغّل المكتبة (محجوبة أو نسخة مش متوافقة).")
                out("   مفيش مشكلة: الأداة هتكمّل على Ollama. لإصلاح الوضع المباشر: pip install -U llama-cpp-python")
        else:
            tag = detect_cuda_tag(runner)
            cmd = llama_cpp_command(tag)
            out(
                f"⚡ بتثبيت llama-cpp-python "
                f"({'GPU ' + tag if tag != 'cpu' else 'CPU: مفيش NVIDIA/CUDA اتلاقى'}), "
                "نسخة جاهزة من غير مترجم: " + " ".join(cmd)
            )
            proc = runner(cmd, capture_output=True, text=True)
            if proc.returncode == 0:
                results["direct"] = "اتثبّت"
                out("✅ الموديل المباشر جاهز")
            else:
                # not a hard failure: the tool falls back to Ollama
                results["direct"] = "اتخطّى (هيرجع لـ Ollama)"
                out("ℹ️  تثبيت llama-cpp-python ماجحش (غالبا نسخة بايثون برّه 3.10-3.12 أو مفيش wheel).")
                out("   مفيش مشكلة: الأداة هتكمّل على Ollama. للمحاولة يدوي: " + " ".join(cmd))
                tail = (proc.stderr or "").strip().splitlines()
                if tail:
                    out("   آخر سطر من الخطأ: " + tail[-1][:200])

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
