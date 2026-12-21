from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

COOKIE = "__Host-ays-demo"
LIFETIME = 12 * 60 * 60
DISABLED = {
    "/api/v1/auth/register", "/api/v1/auth/password-reset", "/api/v1/auth/password-reset/confirm",
    "/api/v1/auth/verify-email",
}


def access_marker():
    return salted_hmac("client-demo", settings.DEMO_ACCESS_CODE, algorithm="sha256").hexdigest()


@never_cache
@csrf_protect
def entry(request):
    if request.method == "POST" and constant_time_compare(request.POST.get("access", ""), settings.DEMO_ACCESS_CODE):
        # Keep QR deep links on the same origin.
        response = HttpResponseRedirect(settings.FRONTEND_BASE_URL + request.get_full_path())
        response.set_signed_cookie(COOKIE, access_marker(), max_age=LIFETIME, secure=True, httponly=True, samesite="Lax")
        return response
    return render(request, "demo_entry.html", {"invalid": request.method == "POST"},
                  status=403 if request.method == "POST" else 200)


class DemoAccess:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/api/v1/health/":
            return self.get_response(request)
        marker = request.get_signed_cookie(COOKIE, default="", max_age=LIFETIME)
        if not constant_time_compare(marker, access_marker()):
            if request.path.startswith("/api/"):
                return JsonResponse({"code": "DEMO_LOCKED", "message": "Reload to enter the demo access code."}, status=403)
            return entry(request)
        if request.path in DISABLED:
            return JsonResponse({"code": "DEMO_ONLY", "message": "Use a demo account. Email is disabled."}, status=403)
        if request.path in {"/register", "/forgot-password", "/reset-password"}:
            return HttpResponseRedirect("/login")
        return self.get_response(request)
