from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView, TokenBlacklistView

from users.views import (
    GuestSessionView,
    LoginView,
    MeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    RegisterView,
    VerifyEmailView,
)

urlpatterns = [
    path("register", RegisterView.as_view(), name="register"),
    path("verify-email", VerifyEmailView.as_view(), name="verify-email"),
    path("password-reset", PasswordResetRequestView.as_view(), name="password-reset"),
    path("password-reset/confirm", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("login", LoginView.as_view(), name="login"),
    path("refresh", TokenRefreshView.as_view(), name="refresh"),
    path("logout", TokenBlacklistView.as_view(), name="logout"),
    path("me", MeView.as_view(), name="me"),
    path("guest-sessions", GuestSessionView.as_view(), name="guest-sessions"),
]
