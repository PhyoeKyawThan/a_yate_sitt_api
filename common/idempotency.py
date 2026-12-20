import hashlib
import json

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from common.models import IdempotencyRecord


class DomainError(APIException):
    def __init__(self, code, message, details=None, status_code=status.HTTP_400_BAD_REQUEST):
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code
        super().__init__(detail={"code": code, "message": message, "details": details or {}})


def request_fingerprint(request):
    data = {}
    source = request.data
    if hasattr(source, "lists"):
        for key, values in source.lists():
            normalized = []
            for value in values:
                if hasattr(value, "read"):
                    position = value.tell()
                    digest = hashlib.sha256()
                    for chunk in value.chunks():
                        digest.update(chunk)
                    value.seek(position)
                    normalized.append({"name": value.name, "sha256": digest.hexdigest()})
                else:
                    normalized.append(value)
            data[key] = normalized
    else:
        data = source
    payload = f"{request.method}:{request.path}:{canonical_json(data)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def actor_key(request):
    user = getattr(request, "user", None)
    if getattr(user, "is_guest", False):
        return f"guest:{user.guest_session_id}"
    if getattr(user, "is_authenticated", False):
        return f"user:{user.pk}"
    return f"anon:{request.META.get('REMOTE_ADDR', 'unknown')}"


def begin_idempotent(request, operation):
    key = request.headers.get("Idempotency-Key")
    if not key:
        raise DomainError("IDEMPOTENCY_REQUIRED", "Idempotency-Key header is required.")
    if len(key) > 100:
        raise DomainError("IDEMPOTENCY_INVALID", "Idempotency-Key is too long.")
    fingerprint = request_fingerprint(request)
    expires_at = timezone.now() + timezone.timedelta(hours=settings.IDEMPOTENCY_HOURS)
    existing = IdempotencyRecord.objects.filter(
        actor_key=actor_key(request), operation=operation, key=key
    ).first()
    if existing:
        if existing.request_hash != fingerprint:
            raise DomainError("IDEMPOTENCY_CONFLICT", "This key was already used with a different request.", status_code=status.HTTP_409_CONFLICT)
        if existing.response_status is None:
            raise DomainError("IDEMPOTENCY_IN_PROGRESS", "This request is already being processed.", status_code=status.HTTP_409_CONFLICT)
        return existing, False
    try:
        record = IdempotencyRecord.objects.create(
            actor_key=actor_key(request),
            operation=operation,
            key=key,
            request_hash=fingerprint,
            expires_at=expires_at,
        )
    except Exception as exc:
        if exc.__class__.__name__ == "IntegrityError":
            raise DomainError("IDEMPOTENCY_IN_PROGRESS", "This request is already being processed.", status_code=status.HTTP_409_CONFLICT)
        raise
    return record, True


def finish_idempotent(record, response_status, response_body, resource=None):
    from rest_framework.renderers import JSONRenderer
    record.response_status = response_status
    record.response_body = json.loads(JSONRenderer().render(response_body).decode("utf-8"))
    if resource is not None:
        record.resource_type = resource.__class__.__name__
        record.resource_id = str(resource.pk)
    record.save(update_fields=("response_status", "response_body", "resource_type", "resource_id"))


def replay_body(record):
    return record.response_body or {"code": "IDEMPOTENCY_REPLAY", "message": "Replayed response."}


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
