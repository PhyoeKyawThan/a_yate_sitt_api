import uuid

from django.utils.deprecation import MiddlewareMixin


class RequestIdMiddleware(MiddlewareMixin):
    def process_request(self, request):
        incoming = request.headers.get("X-Request-ID", "")
        request.request_id = incoming[:100] if incoming else uuid.uuid4().hex

    def process_response(self, request, response):
        response["X-Request-ID"] = getattr(request, "request_id", uuid.uuid4().hex)
        if request.path.startswith("/api/"):
            response["Cache-Control"] = "private, no-store"
        return response
