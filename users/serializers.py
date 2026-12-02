from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from users.models import CustomerProfile, GuestSession, User


class UserSerializer(serializers.ModelSerializer):
    approval_status = serializers.CharField(source="customer_profile.approval_status", read_only=True)
    can_order_delivery = serializers.BooleanField(source="customer_profile.can_order_delivery", read_only=True)
    default_address = serializers.CharField(source="customer_profile.default_address", read_only=True)

    class Meta:
        model = User
        fields = ("id", "email", "full_name", "phone", "role", "email_verified", "approval_status", "can_order_delivery", "default_address", "date_joined")
        read_only_fields = ("id", "email", "role", "email_verified", "date_joined")


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    full_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value.lower()

    def validate_password(self, value):
        validate_password(value)
        return value


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField()
    password = serializers.CharField(write_only=True, min_length=8)

    def validate_password(self, value):
        validate_password(value)
        return value


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)


class ProfileUpdateSerializer(serializers.ModelSerializer):
    default_address = serializers.CharField(source="customer_profile.default_address", required=False, allow_blank=True)

    class Meta:
        model = User
        fields = ("full_name", "phone", "default_address")

    def update(self, instance, validated_data):
        profile_data = validated_data.pop("customer_profile", {})
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if profile_data:
            for field, value in profile_data.items():
                setattr(instance.customer_profile, field, value)
            instance.customer_profile.save()
        return instance


class GuestSessionSerializer(serializers.ModelSerializer):
    token = serializers.CharField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = GuestSession
        fields = ("id", "display_name", "token", "expires_at")


class CustomerApprovalSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    email_verified = serializers.BooleanField(source="user.email_verified", read_only=True)
    default_address = serializers.CharField(read_only=True)

    class Meta:
        model = CustomerProfile
        fields = ("id", "email", "full_name", "phone", "email_verified", "default_address", "approval_status", "approval_reason", "created_at", "approved_at")
        read_only_fields = fields
