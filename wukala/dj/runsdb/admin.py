"""Admin for the run mirror (M85/M86): browse runs, stages and
artifacts, and download artifact files straight from the admin.
"""
from __future__ import annotations

from pathlib import Path

from django.contrib import admin
from django.http import FileResponse, HttpResponseNotFound
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html

from .models import Artifact, Run, Stage


class StageInline(admin.TabularInline):
    model = Stage
    extra = 0
    readonly_fields = ("stage", "role", "model", "status", "attempts",
                       "validation_retries", "tokens_prompt",
                       "tokens_completion")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class ArtifactInline(admin.TabularInline):
    model = Artifact
    extra = 0
    fields = ("name", "size", "download_link")
    readonly_fields = ("name", "size", "download_link")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="تحميل")
    def download_link(self, obj):
        if not obj.pk:
            return ""
        url = reverse(
            "admin:runsdb_run_artifact", args=[obj.run_id, obj.name]
        )
        return format_html('<a href="{}">{}</a>', url, obj.name)


@admin.register(Run)
class RunAdmin(admin.ModelAdmin):
    list_display = ("run_id", "status", "stack", "client_name", "created_at")
    list_filter = ("status", "stack")
    search_fields = ("run_id", "idea", "client_name")
    readonly_fields = ("run_id", "idea", "status", "stack", "client_name",
                       "run_dir", "created_at", "updated_at")
    inlines = [StageInline, ArtifactInline]

    def get_urls(self):
        mine = [
            path(
                "<int:pk>/artifact/<str:name>",
                self.admin_site.admin_view(self.artifact_download),
                name="runsdb_run_artifact",
            ),
        ]
        return mine + super().get_urls()

    def artifact_download(self, request, pk, name):
        """Send one mirrored artifact file (Django FileResponse docs).
        The path is re-resolved under the run dir, so a tampered
        artifact name cannot escape it.
        """
        run = get_object_or_404(Run, pk=pk)
        artifact = get_object_or_404(Artifact, run=run, name=name)
        base = Path(run.run_dir).resolve()
        target = (base / artifact.name).resolve()
        if base not in target.parents or not target.is_file():
            return HttpResponseNotFound("not found")
        return FileResponse(
            open(target, "rb"), as_attachment=True, filename=artifact.name
        )
