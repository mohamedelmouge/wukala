from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from wk_web import auth

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/login/", auth.ThrottledLoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path(
        "accounts/password_change/",
        auth_views.PasswordChangeView.as_view(
            template_name="wk_web/password_change.html",
            success_url="/accounts/password_change/done/",
        ),
        name="password_change",
    ),
    path(
        "accounts/password_change/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="wk_web/password_change_done.html"
        ),
        name="password_change_done",
    ),
    path("", include("wk_web.urls")),
]
