"""Run state: persisted per run so a pipeline can resume after a crash
or after swapping models, and so the user can inspect every decision.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

RUNS_DIR = Path("runs")


@dataclass
class StageRecord:
    stage: str
    role: str
    model: str
    status: str = "pending"  # pending | running | done | failed
    artifact: Optional[str] = None
    summary: str = ""
    attempts: int = 0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    tokens_prompt: int = 0
    tokens_completion: int = 0
    validation_retries: int = 0
    validation_failures: List[str] = field(default_factory=list)


@dataclass
class RunState:
    run_id: str
    idea: str
    created_at: float
    runs_root: str = "runs"
    stages: Dict[str, StageRecord] = field(default_factory=dict)
    status: str = "running"  # running | done | failed | canceled
    client_name: str = ""
    client: str = ""  # client brief snapshot at run start
    stack: str = ""  # tech-stack team key ("" on runs from before M38)
    # M49 (team composition): a second, frontend team key when the idea
    # names backend + frontend frameworks; stack_api marks backend-only
    # mode (JSON API, no templates) - from composition or an explicit ask.
    stack_frontend: str = ""
    stack_api: bool = False
    # M162: the web login name that started the run ("" = CLI / legacy /
    # before M162). Non-superuser staff only see runs they own.
    owner: str = ""

    @classmethod
    def new(
        cls,
        idea: str,
        runs_root: Path = RUNS_DIR,
        client_name: str = "",
        client: str = "",
        owner: str = "",
    ) -> "RunState":
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        return cls(
            run_id=run_id,
            idea=idea,
            created_at=time.time(),
            runs_root=str(runs_root),
            client_name=client_name,
            client=client,
            owner=owner,
        )

    @property
    def dir(self) -> Path:
        return Path(self.runs_root) / self.run_id

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        # M140: write-then-rename. A crash (Ctrl-C, power loss, full disk)
        # in the middle of a direct write_text leaves a truncated
        # state.json that every load - resume, web list, cleanup - then
        # crashes on. The rename is atomic, so readers only ever see the
        # old complete file or the new complete file.
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(self.dir / "state.json")

    @classmethod
    def load(cls, run_dir: Path) -> "RunState":
        data = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        stages = {k: StageRecord(**v) for k, v in data.pop("stages", {}).items()}
        return cls(stages=stages, **data)


def list_runs(runs_dir: Path = RUNS_DIR) -> List[str]:
    if not runs_dir.exists():
        return []
    return sorted(
        (p.name for p in runs_dir.iterdir() if (p / "state.json").exists()),
        reverse=True,
    )
