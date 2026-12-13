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

_threads: list = []  # live workers only (see _remember)

# One execution per run at a time, process-wide. The original had no such
# guard: two resumes of the same run could enter state.save() together, both
# wrote the same .tmp, and on Windows the second replace died with WinError 32
# and left the run stuck. The key is the run id, so different runs still
# execute in parallel.
_active_runs: set[str] = set()
_active_lock = threading.Lock()


class RunBusy(RuntimeError):
    """The run is already executing; a second resume would corrupt it."""


def _claim(run_id: str) -> None:
    with _active_lock:
        if run_id in _active_runs:
            raise RunBusy(run_id)
        _active_runs.add(run_id)


def _release(run_id: str) -> None:
    with _active_lock:
        _active_runs.discard(run_id)


def is_running(run_id: str) -> bool:
    with _active_lock:
        return run_id in _active_runs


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
    if not resume_run_id:
        # backstop: whatever called us, the idea that reaches the model is
        # bounded (the API and the form refuse an over-long one first)
        from .ops import MAX_RUN_IDEA_CHARS

        idea = str(idea or "").strip()[:MAX_RUN_IDEA_CHARS]

    if resume_run_id:
        run = Run.objects.get(run_id=resume_run_id)
    else:
        run = pipe.create_run(
            idea, client_name=client_name, client=client, stack=stack, owner=owner
        )
    run_id = run.run_id
    # claim before the thread starts, so two clicks (or two tabs) cannot both
    # enter the same run
    _claim(run_id)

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
            _release(run_id)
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
    try:
        thread.start()
    except Exception:  # noqa: BLE001 - a thread that never started must not
        _release(run_id)  # leave the run claimed forever
        raise
    _remember(thread)
    return run


def _remember(thread) -> None:
    """Keep a reference to a live worker and drop the finished ones.

    A daemon thread needs no reference to keep running; the list exists so a
    caller can see what is executing. Appending without pruning grew it by one
    object per run for the life of the process - a slow leak on a machine that
    runs this for weeks.
    """
    global _threads
    _threads = [t for t in _threads if t.is_alive()]
    _threads.append(thread)
