from django.contrib import admin

from users.models import CustomerProfile, GuestSession, User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "full_name", "role", "email_verified", "is_active", "date_joined")
    list_filter = ("role", "email_verified", "is_active")
    search_fields = ("email", "full_name", "phone")


@admin.register(CustomerProfile)
class CustomerProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "approval_status", "created_at", "approved_at")
    list_filter = ("approval_status",)
    search_fields = ("user__email", "user__full_name")


@admin.register(GuestSession)
class GuestSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "display_name", "created_at", "expires_at", "revoked_at")
    search_fields = ("display_name",)
