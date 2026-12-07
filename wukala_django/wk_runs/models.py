"""Runs, stages, artifacts and the activity log as Django models.

The database is the source of truth for run STATE (status, stages,
tokens, who owns it). The run folder on disk still holds the files a
person opens (01-research.md ... deliverable/), because the deliverable
is real code that gets zipped, audited and shipped. Artifact rows keep a
copy of each markdown artifact so the admin can read them.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone

STATUS_CHOICES = [
    ("running", "شغالة"),
    ("done", "خلصت"),
    ("failed", "فشلت"),
    ("canceled", "اتلغت"),
]
STAGE_STATUS_CHOICES = [
    ("pending", "مستنية"),
    ("running", "شغالة"),
    ("done", "خلصت"),
    ("failed", "فشلت"),
]


def new_run_id() -> str:
    import time
    import uuid

    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


class Run(models.Model):
    run_id = models.CharField("المعرّف", max_length=64, unique=True, default=new_run_id)
    idea = models.TextField("الفكرة")
    status = models.CharField("الحالة", max_length=16, choices=STATUS_CHOICES, default="running", db_index=True)
    stack = models.CharField("الفريق التقني", max_length=32, blank=True, db_index=True)
    stack_frontend = models.CharField(max_length=32, blank=True)
    stack_api = models.BooleanField(default=False)
    client_name = models.CharField("العميل", max_length=128, blank=True)
    client = models.TextField("ملف العميل", blank=True)
    run_dir = models.CharField("مجلد التشغيلة", max_length=500, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="wk_runs", verbose_name="صاحب التشغيلة",
    )
    created_at = models.DateTimeField("اتعملت", default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "تشغيلة"
        verbose_name_plural = "التشغيلات"

    def __str__(self) -> str:
        return f"{self.run_id} ({self.status})"

    @property
    def dir(self) -> Path:
        """Where this run's files live. Stored on the row so a run keeps
        its folder even if the runs root moves (and so the parity check can
        run both engines in temporary folders)."""
        if self.run_dir:
            return Path(self.run_dir)
        return Path(settings.WUKALA_RUNS_DIR) / self.run_id

    @property
    def stage_map(self) -> dict:
        return {s.key: s for s in self.stages.all()}


class Stage(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="stages")
    key = models.CharField(max_length=32)
    role = models.CharField(max_length=32, blank=True)
    model = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=16, choices=STAGE_STATUS_CHOICES, default="pending")
    artifact = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    attempts = models.IntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    tokens_prompt = models.IntegerField(default=0)
    tokens_completion = models.IntegerField(default=0)
    validation_retries = models.IntegerField(default=0)
    validation_failures = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "key"], name="wk_stage_unique_per_run")
        ]

    def __str__(self) -> str:
        return f"{self.run.run_id}:{self.key}"


class Artifact(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="artifacts")
    name = models.CharField(max_length=200)
    content = models.TextField(blank=True)
    size = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["run", "name"], name="wk_artifact_unique_per_run")
        ]

    def __str__(self) -> str:
        return self.name


class Event(models.Model):
    """One line of the run's activity log (also written to 00-activity.log)."""

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(default=timezone.now)
    message = models.TextField()

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.message[:80]
