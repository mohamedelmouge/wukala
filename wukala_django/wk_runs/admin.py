"""Admin for the runs: readable for a non-programmer, and honest about
what is safe to touch. Run state is written by the engine, so the admin
is mainly for looking: status, stages, artifacts, the activity log, and
who owns a run."""
from __future__ import annotations

from django.contrib import admin

from .models import Artifact, ConfigChange, Event, Run, Stage


class StageInline(admin.TabularInline):
    model = Stage
    extra = 0
    can_delete = False
    fields = ("key", "role", "model", "status", "attempts", "artifact", "started_at", "finished_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class ArtifactInline(admin.TabularInline):
    model = Artifact
    extra = 0
    fields = ("name", "size", "updated_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ConfigChange)
class ConfigChangeAdmin(admin.ModelAdmin):
    list_display = ("at", "user", "key", "summary")
    readonly_fields = ("at", "user", "key", "summary")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Run)
class RunAdmin(admin.ModelAdmin):
    list_display = ("run_id", "idea_short", "status", "stack", "client_name", "owner", "created_at")
    list_filter = ("status", "stack", "created_at")
    search_fields = ("run_id", "idea", "client_name")
    date_hierarchy = "created_at"
    readonly_fields = ("run_id", "created_at", "updated_at")
    inlines = [StageInline, ArtifactInline]
    fieldsets = (
        ("الفكرة", {"fields": ("run_id", "idea", "client_name", "client")}),
        ("الحالة", {"fields": ("status", "stack", "stack_frontend", "stack_api", "owner")}),
        ("التواريخ", {"fields": ("created_at", "updated_at")}),
    )

    @admin.display(description="الفكرة")
    def idea_short(self, obj):
        return (obj.idea or "")[:70]


@admin.register(Artifact)
class ArtifactAdmin(admin.ModelAdmin):
    list_display = ("name", "run", "size", "updated_at")
    search_fields = ("name", "run__run_id")
    readonly_fields = ("run", "name", "content", "size", "updated_at")

    def has_add_permission(self, request):
        return False


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("run", "at", "message")
    search_fields = ("message", "run__run_id")
    readonly_fields = ("run", "at", "message")

    def has_add_permission(self, request):
        return False


admin.site.site_header = "وكالة - إدارة الشركة"
admin.site.site_title = "وكالة"
admin.site.index_title = "التشغيلات والوكلاء"
