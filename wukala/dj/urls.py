from django.contrib import admin
from django.urls import path

from . import views, views_company, views_insights, views_runs
from .runsdb import views as runsdb_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("app/", runsdb_views.run_list_page),
    path("app/runs/<str:run_id>/", runsdb_views.run_detail_page, name="runsdb-run-detail-page"),
    path("", views.index),
    path("static/admin/<path:rest>", views.admin_static),
    path("static/<str:name>", views.static_file),
    path("api/health", views.health),
    path("api/config", views_insights.config_view),
    path("api/doctor", views_insights.doctor),
    path("api/onboarding", views_insights.onboarding),
    path("api/stats", views_insights.stats),
    path("api/search", views_insights.search),
    path("api/digest", views_insights.digest),
    path("api/clients", views_company.clients_collection),
    path("api/clients/<str:cid>/delete", views_company.client_delete),
    path("api/ideas", views_company.ideas_collection),
    path("api/ideas/<str:idea_id>/delete", views_company.idea_delete),
    path("api/ideas/<str:idea_id>/start", views_company.idea_start),
    path("api/queue", views_company.queue_collection),
    path("api/queue/<str:qid>/delete", views_company.queue_delete),
    path("api/schedules", views_company.schedules_collection),
    path("api/schedules/<str:sid>/delete", views_company.schedule_delete),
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
