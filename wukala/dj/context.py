"""Runtime context for the Django views.

The stdlib server kept this on the HTTPServer instance; Django views are
plain functions, so the runner configures this once at startup and views
read it. One process serves one company, so module state is fine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config


@dataclass
class DjContext:
    config: Config = field(default_factory=Config)
    provider: str = "openai"
    runs_root: Path = Path("runs")


CTX = DjContext()


def set_context(config: Config, provider: str, runs_root: Path) -> None:
    CTX.config = config
    CTX.provider = provider
    CTX.runs_root = runs_root
