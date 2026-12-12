"""wukala_doctor - is the model server reachable, and which models exist?

    python3 manage.py wukala_doctor

Same lines `python3 -m wukala doctor` prints for the server and the remote
roles. The direct-GGUF branch and the GPU advice need the direct/speed
modules, which are not ported yet; PORTING.md tracks them.
"""
from __future__ import annotations

import sys

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core.config import load_config
from wk_core.llm import LLMError, OpenAICompatibleClient
from wk_core.providers import provider_lines, provider_table, split_model
from wk_core.remote import doctor_lines
from wk_teams.roles import ROLES

# The range the suite is actually run on. Django 5.2 lists 3.10-3.14 in its
# own metadata, but it installs and the whole suite passes on 3.15 too, so the
# range here is the tested one, not the metadata one.
MIN_PYTHON = (3, 10)
MAX_PYTHON = (3, 15)
SUPPORTED_PYTHON_TEXT = f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]} - {MAX_PYTHON[0]}.{MAX_PYTHON[1]}"


def python_line(version: tuple[int, int, int] | None = None) -> str:
    """One line: which Python is running and which range is tested."""
    major, minor, micro = version or (
        sys.version_info.major,
        sys.version_info.minor,
        sys.version_info.micro,
    )
    line = f"بايثون: {major}.{minor}.{micro} (المجرب: {SUPPORTED_PYTHON_TEXT})"
    if (major, minor) > MAX_PYTHON:
        line += " - نسختك أحدث من المجرب: شغّل `python -m pytest tests` الأول، لو عدّى يبقى تمام"
    return line


class Command(BaseCommand):
    help = "اتأكد إن سيرفر الموديل شغال واعرض الموديلات"

    def add_arguments(self, parser):
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        self.stdout.write(python_line())
        for line in doctor_lines(config, ROLES):
            self.stdout.write(line)
        for line in provider_lines(config, ROLES):
            self.stdout.write(line)
        from wk_core.direct import list_ollama_models, resolve_model, wants_direct

        if wants_direct(config):
            models_dir = config.raw.get("endpoint", {}).get("models_dir")
            found = list_ollama_models(models_dir)
            self.stdout.write(
                f"الموديل المباشر (الافتراضي): {len(found)} GGUF model(s) found "
                "(بدون سيرفر Ollama):"
            )
            for name, blob in sorted(found.items()):
                self.stdout.write(f"  - {name}  ({blob.stat().st_size // 2**20} MB)")
            for r in ROLES:
                if config.model_for(r.key).startswith("remote:"):
                    continue  # lives at the provider, nothing local to resolve
                try:
                    resolve_model(config.model_for(r.key), models_dir)
                except LLMError as exc:
                    self.stdout.write(f"warning ({r.key}): {exc}")
                    break
            try:
                import llama_cpp  # noqa: F401

                self.stdout.write("llama-cpp-python: OK")
            except (ImportError, OSError) as exc:
                # a blocked native dll (OSError) is as graceful as a missing
                # package: say it in Arabic and move on to Ollama
                self.stdout.write(
                    f"llama-cpp-python مش شغال ({exc.__class__.__name__}) - الأداة "
                    "هتكمل بسيرفر Ollama. لو عايز الوضع المباشر سطّب نسخة متوافقة: "
                    "pip install -U llama-cpp-python"
                )
            return
        client = OpenAICompatibleClient(config.base_url, api_key=config.api_key)
        try:
            models = client.list_models()
        except LLMError as exc:
            self.stderr.write(f"NOT OK: {exc}")
            raise SystemExit(1)
        self.stdout.write(f"OK: {config.base_url} reachable, {len(models)} model(s):")
        for m in models:
            self.stdout.write(f"  - {m}")
        missing = [
            r.key
            for r in ROLES
            if config.model_for(r.key) not in models
            and not config.model_for(r.key).startswith("remote:")
            and not split_model(config.model_for(r.key), provider_table(config))[0]
        ]
        if missing and models:
            self.stdout.write(
                "warning: configured model not pulled yet for roles: " + ", ".join(missing)
            )
        from wk_core.speed import advice_ar, classify, fetch_ps

        try:
            for line in advice_ar(classify(fetch_ps(config.base_url))):
                self.stdout.write("GPU: " + line)
        except Exception:
            # a server that is not Ollama still gets an answer, not a traceback
            self.stdout.write(
                "GPU: مقدرتش أقرا /api/ps (مش Ollama؟). شغّل `ollama ps` وبص على عمود PROCESSOR."
            )
