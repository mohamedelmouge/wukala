from django.urls import path

from . import views

app_name = "wk_web"

urlpatterns = [
    path("", views.run_list, name="run_list"),
    path("app/", views.run_list, name="run_list_short"),
    path("app/start/", views.start_run, name="start_run"),
    path("app/runs/<str:run_id>/", views.run_detail, name="run_detail"),
    path("app/runs/<str:run_id>/files/<path:name>", views.artifact, name="artifact"),
    path("app/runs/<str:run_id>/cancel/", views.cancel_run, name="cancel_run"),
    path("app/runs/<str:run_id>/resume/", views.resume_run, name="resume_run"),
]
