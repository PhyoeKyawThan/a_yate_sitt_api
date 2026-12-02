from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def health(request):
    return JsonResponse({"status": "ok", "service": "a-yate-sit"})


urlpatterns = [
    path("admin/", admin.site.urls),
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
