"""Admin for the run mirror (M85): browse runs, stages and artifacts."""
from __future__ import annotations

from django.contrib import admin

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
    readonly_fields = ("name", "path", "size")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Run)
class RunAdmin(admin.ModelAdmin):
    list_display = ("run_id", "status", "stack", "client_name", "created_at")
    list_filter = ("status", "stack")
    search_fields = ("run_id", "idea", "client_name")
    readonly_fields = ("run_id", "idea", "status", "stack", "client_name",
                       "run_dir", "created_at", "updated_at")
    inlines = [StageInline, ArtifactInline]
