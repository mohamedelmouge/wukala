from django.urls import path

from . import views

urlpatterns = [
    path("", views.index),
    path("static/<str:name>", views.static_file),
    path("api/health", views.health),
]
