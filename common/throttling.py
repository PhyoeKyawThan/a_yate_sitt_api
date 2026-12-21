from rest_framework.throttling import ScopedRateThrottle, UserRateThrottle


class PrincipalRateThrottle(UserRateThrottle):
    """Guest principals have no user PK. Give each session its own polling budget."""

    def get_cache_key(self, request, view):
        if getattr(request.user, "is_guest", False):
            return self.cache_format % {"scope": self.scope, "ident": f"guest:{request.user.guest_session_id}"}
        return super().get_cache_key(request, view)


class PublicAuthRateThrottle(ScopedRateThrottle):
    """Keep account creation and recovery limits independent of guest credentials."""

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
