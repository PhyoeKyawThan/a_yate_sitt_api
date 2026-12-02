from common.models import AuditEvent


def record_audit(request, action, target, *, reason="", metadata=None):
    user = getattr(request, "user", None)
    is_guest = bool(getattr(user, "is_guest", False))
    actor_role = getattr(user, "role", "ANONYMOUS") or "ANONYMOUS"
    return AuditEvent.objects.create(
        action=action,
        actor_user=None if is_guest or not getattr(user, "is_authenticated", False) else user,
        actor_guest=user.guest_session if is_guest else None,
        actor_role=actor_role,
        target_type=target.__class__.__name__ if target is not None else "System",
        target_id=str(target.pk) if target is not None else "",
        reason=reason,
        metadata=metadata or {},
        request_id=getattr(request, "request_id", ""),
    )
