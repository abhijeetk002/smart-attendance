import os
from django.contrib import admin
from django.urls import include, path

# Secret admin URL — not /admin/ anymore, only you know this path
ADMIN_PATH = os.environ.get("ADMIN_URL_PATH", "site-control-panel")

urlpatterns = [
    path(f"{ADMIN_PATH}/", admin.site.urls),
    path("", include("core.urls")),
]
