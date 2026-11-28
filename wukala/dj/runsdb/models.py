"""Database mirror of the run JSON files (M85 - the Django port).

The runs/ folder stays canonical - the terminal, the JSON API and the
zip-standalone engine all read it. These models mirror it so a Django
developer can query runs with the ORM and browse them in the admin.
sync.py is the one writer; nothing here writes back to the files.
"""
from __future__ import annotations

from django.db import models


class Run(models.Model):
    run_id = models.CharField(max_length=64, unique=True)
    idea = models.TextField()
    status = models.CharField(max_length=16, db_index=True)
    stack = models.CharField(max_length=32, blank=True, db_index=True)
    client_name = models.CharField(max_length=128, blank=True)
    run_dir = models.CharField(max_length=300)
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.run_id} ({self.status})"


class Stage(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="stages")
    stage = models.CharField(max_length=32)
    role = models.CharField(max_length=32, blank=True)
    model = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=16)
    attempts = models.IntegerField(default=0)
    validation_retries = models.IntegerField(default=0)
    summary = models.TextField(blank=True)
    tokens_prompt = models.IntegerField(default=0)
    tokens_completion = models.IntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["run", "stage"], name="runsdb_stage_unique_per_run"
            )
        ]
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.run_id_or_empty()}:{self.stage}"

    def run_id_or_empty(self) -> str:
        return self.run.run_id if self.run_id else ""


class Artifact(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="artifacts")
    name = models.CharField(max_length=128)
    path = models.CharField(max_length=300)
    size = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["run", "name"], name="runsdb_artifact_unique_per_run"
            )
        ]

    def __str__(self) -> str:
        return self.name
