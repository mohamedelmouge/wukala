"""Runtime context for the Django views.

The stdlib server kept this on the HTTPServer instance; Django views are
plain functions, so the runner configures this once at startup and views
read it. One process serves one company, so module state is fine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from ..ops import CompanyOps


@dataclass
class DjContext:
    ops: CompanyOps = field(
        default_factory=lambda: CompanyOps(Config(), "openai", Path("runs"))
    )


CTX = DjContext()


def set_context(config: Config, provider: str, runs_root: Path) -> None:
    CTX.ops = CompanyOps(config, provider, Path(runs_root))
