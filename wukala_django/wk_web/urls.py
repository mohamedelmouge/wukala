from django.urls import path

from . import api, views

app_name = "wk_web"

urlpatterns = [
    path("", views.run_list, name="run_list"),
    path("app/", views.run_list, name="run_list_short"),
    path("app/start/", views.start_run, name="start_run"),
    path("app/runs/<str:run_id>/", views.run_detail, name="run_detail"),
    path("app/runs/<str:run_id>/files/<path:name>", views.artifact, name="artifact"),
    path("app/runs/<str:run_id>/cancel/", views.cancel_run, name="cancel_run"),
    path("app/runs/<str:run_id>/resume/", views.resume_run, name="resume_run"),
    # JSON API (the surface the tool's own client talks to)
    path("api/runs", api.runs_collection, name="api_runs"),
    path("api/runs/start", api.runs_start, name="api_runs_start"),
    path("api/stats", api.stats, name="api_stats"),
    path("api/health", api.health, name="api_health"),
    path("api/search", api.search, name="api_search"),
    path("api/runs/<str:run_id>", api.run_detail, name="api_run"),
    path("api/runs/<str:run_id>/log", api.run_log, name="api_run_log"),
    path("api/runs/<str:run_id>/live", api.run_live, name="api_run_live"),
    path("api/runs/<str:run_id>/diff", api.run_diff, name="api_run_diff"),
    path("api/runs/<str:run_id>/file", api.run_file, name="api_run_file"),
    path("api/runs/<str:run_id>/export", api.run_export, name="api_run_export"),
    path("api/runs/<str:run_id>/download", api.run_download, name="api_run_download"),
    path("api/runs/<str:run_id>/cancel", api.run_cancel, name="api_run_cancel"),
    path("api/digest", api.digest, name="api_digest"),
    path("api/doctor", api.doctor, name="api_doctor"),
    path("api/onboarding", api.onboarding, name="api_onboarding"),
    path("api/config", api.config_view, name="api_config"),
    path("api/runs/<str:run_id>/pin", api.run_pin, name="api_run_pin"),
    path("api/runs/<str:run_id>/archive", api.run_archive, name="api_run_archive"),
    path("api/clients", api.clients_collection, name="api_clients"),
    path("api/clients/<str:client_id>/delete", api.clients_delete, name="api_clients_delete"),
    path("api/ideas", api.ideas_collection, name="api_ideas"),
    path("api/ideas/<str:idea_id>/delete", api.ideas_delete, name="api_ideas_delete"),
    path("api/ideas/<str:idea_id>/start", api.ideas_start, name="api_ideas_start"),
    path("api/queue", api.queue_collection, name="api_queue"),
    path("api/queue/<str:qid>/delete", api.queue_delete, name="api_queue_delete"),
    path("api/schedules", api.schedules_collection, name="api_schedules"),
    path("api/schedules/<str:sid>/delete", api.schedules_delete, name="api_schedules_delete"),
]
