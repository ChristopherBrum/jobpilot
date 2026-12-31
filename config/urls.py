"""Root URL configuration for JobPilot."""
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path(
        ".well-known/appspecific/com.chrome.devtools.json",
        lambda _request: HttpResponse(status=204),
    ),
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
]
