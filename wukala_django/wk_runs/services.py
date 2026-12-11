"""Starting runs from the web layer.

A run executes in a background thread inside the same process (one
company, one process - the same model the original tool uses). The
function returns as soon as the Run row exists, so the page can show
progress while the agents work.
"""
from __future__ import annotations

import threading

from django.conf import settings

import logging

from wk_core.config import load_config
from wk_core.direct import make_client
from wk_core.llm import MockLLM
from wk_core.providers import build_router

log = logging.getLogger(__name__)

from .engine import Pipeline
from .models import Run

_threads: list = []


def build_llm(provider: str):
    if provider == "mock":
        return MockLLM()
    config = load_config(settings.WUKALA_CONFIG or None)
    # direct GGUF when llama-cpp is usable, else the Ollama endpoint; the
    # fallback warns once through the log instead of printing to stdout
    local = make_client(config, warn=log.warning)
    # A config with no "providers" section and no "remote" base_url gets the
    # plain local client back, so existing Ollama setups behave exactly as
    # before (M164).
    return build_router(config, local)


def make_pipeline(provider: str = "openai", progress=None) -> Pipeline:
    config = load_config(settings.WUKALA_CONFIG or None)
    return Pipeline(config, build_llm(provider), runs_root=settings.WUKALA_RUNS_DIR, progress=progress)


def start_run_background(
    idea: str = "",
    client_name: str = "",
    client: str = "",
    stack: str = "",
    owner=None,
    resume_run_id: str = "",
    provider: str = "",
    on_done=None,
) -> Run:
    """Create the run (or pick the failed one up), then execute it in a
    daemon thread. Returns the Run row right away."""
    from django.db import close_old_connections

    from .models import Event

    provider = provider or getattr(settings, "WUKALA_PROVIDER", "openai")
    pipe = make_pipeline(provider)

    if resume_run_id:
        run = Run.objects.get(run_id=resume_run_id)
    else:
        run = pipe.create_run(
            idea, client_name=client_name, client=client, stack=stack, owner=owner
        )
    run_id = run.run_id

    def work():
        try:
            if resume_run_id:
                pipe.resume(run_id)
            else:
                pipe.execute(Run.objects.get(run_id=run_id))
        except Exception as exc:  # noqa: BLE001 - a crashed thread must not lose the run
            close_old_connections()
            Run.objects.filter(run_id=run_id).update(status="failed")
            target = Run.objects.filter(run_id=run_id).first()
            if target is not None:
                Event.objects.create(
                    run=target, message=f"وقفت التشغيلة بخطأ غير متوقع: {str(exc)[:200]}"
                )
        finally:
            close_old_connections()
            # webhook notifications: fired here, where the original fired them
            # (after the run thread ends, for both start and resume), and never
            # allowed to break the run
            try:
                from wk_core.notify import notify_run_finished

                finished = Run.objects.filter(run_id=run_id).first()
                if finished is not None:
                    notify_run_finished(pipe.config, finished)
            except Exception:  # noqa: BLE001 - a webhook is never the run's problem
                pass
            # the queue used to be advanced from a callback inside this thread
            # in the original; without the hook a queued item never learns that
            # its run finished unless something calls the tick
            if on_done is not None:
                close_old_connections()
                try:
                    on_done(Run.objects.filter(run_id=run_id).first())
                except Exception:  # noqa: BLE001 - the run already finished
                    pass

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    _threads.append(thread)
    return run
