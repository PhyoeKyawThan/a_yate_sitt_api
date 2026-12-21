import pyotp
from django.conf import settings
from django.utils import timezone
from rest_framework import generics, serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from common.audit import record_audit
from common.idempotency import DomainError
from common.throttling import PublicAuthRateThrottle
from common.permissions import IsAdmin
from common.utils import hash_token, new_token, tokens_match
from users.models import CustomerProfile, GuestSession, PasswordResetToken, User
from users.serializers import (
    AdminStaffActiveSerializer,
    AdminStaffCreateSerializer,
    AdminStaffSerializer,
    CustomerApprovalSerializer,
    GuestSessionSerializer,
    LoginSerializer,
    ProfileUpdateSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    RegisterSerializer,
    UserSerializer,
    VerifyEmailSerializer,
)
from users.services import send_password_reset_email, send_verification_email


class AppTokenObtainSerializer(TokenObtainSerializer):
    token_class = RefreshToken
    otp = serializers.RegexField(r"^[0-9]{6}$", required=False, write_only=True)

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["email_verified"] = user.email_verified
        return token

    def validate(self, attrs):
        super().validate(attrs)
        admin_mfa = self.user.role == User.Role.ADMIN and settings.ADMIN_MFA_REQUIRED
        if admin_mfa:
            secret = settings.ADMIN_TOTP_SECRETS.get(self.user.email.lower())
            if not secret:
                raise DomainError("ADMIN_OTP_UNAVAILABLE", "Contact the operator for authenticator enrollment.", status_code=403)
            if "otp" not in attrs:
                raise DomainError("ADMIN_OTP_REQUIRED", "Enter your authenticator code.", status_code=403)
            now = timezone.now()
            otp = pyotp.TOTP(secret)
            step = otp.timecode(now)
            if not otp.verify(attrs["otp"], for_time=now) or not User.objects.filter(
                pk=self.user.pk, last_admin_otp_step__lt=step
            ).update(last_admin_otp_step=step):
                raise DomainError("ADMIN_OTP_INVALID", "Enter a fresh authenticator code.", status_code=403)
        refresh = self.get_token(self.user)
        refresh["admin_mfa"] = admin_mfa
        return {"access": str(refresh.access_token), "refresh": str(refresh), "user": UserSerializer(self.user).data}


class LoginView(TokenObtainPairView):
    throttle_classes = (PublicAuthRateThrottle,)
    throttle_scope = "login"
    serializer_class = AppTokenObtainSerializer
    permission_classes = (AllowAny,)


class RegisterView(APIView):
    throttle_classes = (PublicAuthRateThrottle,)
    throttle_scope = "register"
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = User.objects.create_user(
            email=data["email"],
            password=data["password"],
            full_name=data["full_name"],
            phone=data.get("phone", ""),
            role=User.Role.CUSTOMER,
        )
        profile = CustomerProfile.objects.create(user=user)
        token = profile.issue_verification_token()
        send_verification_email(profile, token)
        record_audit(request, "CUSTOMER_REGISTERED", user, metadata={"email": user.email})
        from notifications.services import notify_roles
        notify_roles(
            [User.Role.ADMIN],
            title="New customer",
            body=f"{user.full_name} is waiting for delivery approval.",
            kind="CUSTOMER_APPROVAL",
            data={"href": "/staff-admin/approvals", "kind": "CUSTOMER_APPROVAL"},
        )
        payload = {"user": UserSerializer(user).data}
        if settings.DEBUG:
            payload["verification_token"] = token
        return Response(payload, status=status.HTTP_201_CREATED)


class VerifyEmailView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw_token = serializer.validated_data["token"]
        profile = CustomerProfile.objects.filter(verification_token_hash=hash_token(raw_token)).select_related("user").first()
        if profile is None or profile.user.email_verified:
            return Response({"code": "VERIFICATION_INVALID", "message": "Verification token is invalid or already used.", "details": {}}, status=status.HTTP_400_BAD_REQUEST)
        profile.user.email_verified = True
        profile.user.save(update_fields=("email_verified",))
        profile.verification_token_hash = ""
        profile.save(update_fields=("verification_token_hash",))
        record_audit(request, "CUSTOMER_EMAIL_VERIFIED", profile.user)
        return Response({"user": UserSerializer(profile.user).data})


class MeView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if getattr(request.user, "is_guest", False):
            return Response({"code": "AUTH_REQUIRED", "message": "A customer or staff account is required.", "details": {}}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(UserSerializer(request.user).data)

    def patch(self, request):
        if getattr(request.user, "is_guest", False):
            return Response({"code": "AUTH_REQUIRED", "message": "A customer or staff account is required.", "details": {}}, status=status.HTTP_401_UNAUTHORIZED)
        serializer = ProfileUpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        record_audit(request, "PROFILE_UPDATED", request.user)
        return Response(UserSerializer(request.user).data)


class PasswordResetRequestView(APIView):
    throttle_classes = (PublicAuthRateThrottle,)
    throttle_scope = "recovery"
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].lower()
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        payload = {"message": "If an account exists for that email, a reset message was sent."}
        if user is not None:
            raw = new_token()
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
            PasswordResetToken.objects.create(
                user=user,
                token_hash=hash_token(raw),
                expires_at=timezone.now() + timezone.timedelta(hours=1),
            )
            send_password_reset_email(user, raw)
            record_audit(request, "PASSWORD_RESET_REQUESTED", user)
            if settings.DEBUG:
                payload["reset_token"] = raw
        return Response(payload)


class PasswordResetConfirmView(APIView):
    throttle_classes = (PublicAuthRateThrottle,)
    throttle_scope = "recovery"
    permission_classes = (AllowAny,)

    def post(self, request):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError

        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw = serializer.validated_data["token"]
        password = serializer.validated_data["password"]
        token = PasswordResetToken.objects.select_related("user").filter(token_hash=hash_token(raw)).first()
        if token is None or not token.is_open:
            return Response({"code": "RESET_INVALID", "message": "This reset link is invalid or expired.", "details": {}}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(password, token.user)
        except DjangoValidationError as exc:
            return Response({"code": "INVALID_PASSWORD", "message": " ".join(exc.messages), "details": {}}, status=status.HTTP_400_BAD_REQUEST)
        token.user.set_password(password)
        token.user.save(update_fields=("password",))
        token.used_at = timezone.now()
        token.save(update_fields=("used_at",))
        record_audit(request, "PASSWORD_RESET_COMPLETED", token.user)
        return Response({"message": "Password updated."})


class GuestSessionView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    def post(self, request):
        display_name = str(request.data.get("display_name", ""))[:100]
        raw_token = new_token()
        session = GuestSession.objects.create(
            token_hash=hash_token(raw_token),
            display_name=display_name,
            expires_at=timezone.now() + timezone.timedelta(days=settings.GUEST_SESSION_DAYS),
        )
        payload = {"id": session.pk, "display_name": session.display_name, "token": raw_token, "expires_at": session.expires_at}
        return Response(payload, status=status.HTTP_201_CREATED)


class CustomerApprovalListView(generics.ListAPIView):
    serializer_class = CustomerApprovalSerializer
    permission_classes = (IsAdmin,)
    queryset = CustomerProfile.objects.select_related("user").all().order_by("-created_at")

    def get_queryset(self):
        queryset = super().get_queryset()
        approval_status = self.request.query_params.get("status")
        if approval_status:
            queryset = queryset.filter(approval_status=approval_status)
        return queryset


class CustomerApprovalActionView(APIView):
    permission_classes = (IsAdmin,)

    def post(self, request, pk, action):
        profile = generics.get_object_or_404(CustomerProfile.objects.select_related("user"), pk=pk)
        if not profile.user.email_verified:
            return Response({"code": "EMAIL_NOT_VERIFIED", "message": "Customer email must be verified before approval.", "details": {}}, status=status.HTTP_400_BAD_REQUEST)
        reason = str(request.data.get("reason", ""))[:500]
        if action == "approve":
            profile.approval_status = CustomerProfile.ApprovalStatus.APPROVED
            profile.approved_at = timezone.now()
            profile.approved_by = request.user
            profile.approval_reason = ""
            profile.save(update_fields=("approval_status", "approved_at", "approved_by", "approval_reason"))
            record_audit(request, "CUSTOMER_APPROVED", profile.user)
            from notifications.services import create_notification
            create_notification(
                user=profile.user,
                title="Delivery access approved",
                body="You can place delivery orders now.",
                kind="ACCOUNT",
                data={"href": "/(customer)/(tabs)/account", "kind": "ACCOUNT"},
            )
        elif action == "reject":
            if not reason:
                return Response({"code": "REASON_REQUIRED", "message": "A rejection reason is required.", "details": {}}, status=status.HTTP_400_BAD_REQUEST)
            profile.approval_status = CustomerProfile.ApprovalStatus.REJECTED
            profile.approval_reason = reason
            profile.save(update_fields=("approval_status", "approval_reason"))
            record_audit(request, "CUSTOMER_REJECTED", profile.user, reason=reason)
            from notifications.services import create_notification
            create_notification(
                user=profile.user,
                title="Delivery request update",
                body="Your delivery request was not approved.",
                kind="ACCOUNT",
                data={"href": "/(customer)/(tabs)/account", "kind": "ACCOUNT"},
            )
        else:
            return Response({"code": "INVALID_ACTION", "message": "Unknown approval action.", "details": {}}, status=status.HTTP_404_NOT_FOUND)
        return Response(CustomerApprovalSerializer(profile).data)


class AdminStaffListCreateView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        staff = User.objects.filter(role__in=(User.Role.CASHIER, User.Role.KITCHEN)).order_by("role", "full_name", "id")
        return Response(AdminStaffSerializer(staff, many=True).data)

    def post(self, request):
        serializer = AdminStaffCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        record_audit(request, "STAFF_ACCOUNT_CREATED", user, metadata={"role": user.role})
        return Response(AdminStaffSerializer(user).data, status=status.HTTP_201_CREATED)


class AdminStaffDetailView(APIView):
    permission_classes = (IsAdmin,)

    def patch(self, request, pk):
        staff = User.objects.filter(pk=pk, role__in=(User.Role.CASHIER, User.Role.KITCHEN)).first()
        if staff is None:
            return Response({"code": "STAFF_NOT_FOUND", "message": "Staff account not found.", "details": {}}, status=status.HTTP_404_NOT_FOUND)
        serializer = AdminStaffActiveSerializer(staff, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        staff = serializer.save()
        record_audit(request, "STAFF_ACCOUNT_STATUS_UPDATED", staff, metadata={"is_active": staff.is_active})
        return Response(AdminStaffSerializer(staff).data)
