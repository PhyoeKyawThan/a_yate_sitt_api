from pathlib import Path

from django.conf import settings
from django.db import DatabaseError, connection
from django.contrib import admin
from django.http import FileResponse, JsonResponse
from django.urls import include, path, re_path
from django.views.decorators.http import require_safe


def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "service": "a-yate-sit"})


urlpatterns = [
    path("api/v1/auth/", include("users.urls")),
    path("api/v1/", include("users.admin_urls")),
    path("api/v1/", include("catalog.urls")),
    path("api/v1/", include("tables_qr.urls")),
    path("api/v1/", include("orders.urls")),
    path("api/v1/", include("payments.urls")),
    path("api/v1/", include("kitchen.urls")),
    path("api/v1/", include("delivery.urls")),
    path("api/v1/", include("operations.urls")),
    path("api/v1/", include("notifications.urls")),
    path("api/v1/health/", health, name="health"),
]

if settings.DEBUG:
    urlpatterns.append(path("admin/", admin.site.urls))


@require_safe
def frontend(request):
    response = FileResponse((Path(settings.FRONTEND_DIST_ROOT) / "index.html").open("rb"), content_type="text/html")
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


if settings.FRONTEND_DIST_ROOT:
    urlpatterns.append(re_path(
        r"^(?:(?:login|register|forgot-password|reset-password|menu|checkout|account|table|scan|orders|"
        r"notifications|pos|kitchen|payments|delivery|(?:session|order)/[0-9]+|(?:qr|staff-admin)/[\w-]+)/?)?$",
        frontend,
    ))
