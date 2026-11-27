from django.urls import path

from . import views, views_runs

urlpatterns = [
    path("", views.index),
    path("static/<str:name>", views.static_file),
    path("api/health", views.health),
    path("api/runs", views_runs.runs_collection),
    path("api/runs/<str:run_id>", views_runs.run_detail),
    path("api/runs/<str:run_id>/live", views_runs.run_live),
    path("api/runs/<str:run_id>/diff", views_runs.run_diff),
    path("api/runs/<str:run_id>/download", views_runs.run_download),
    path("api/runs/<str:run_id>/export", views_runs.run_export),
    path("api/runs/<str:run_id>/log", views_runs.run_log),
    path("api/runs/<str:run_id>/file", views_runs.run_file),
    path("api/runs/<str:run_id>/resume", views_runs.run_resume),
    path("api/runs/<str:run_id>/note", views_runs.run_note),
    path("api/runs/<str:run_id>/cancel", views_runs.run_cancel),
    path("api/runs/<str:run_id>/pin", views_runs.run_pin),
    path("api/runs/<str:run_id>/archive", views_runs.run_archive),
    path("api/runs/<str:run_id>/delete", views_runs.run_delete),
]
