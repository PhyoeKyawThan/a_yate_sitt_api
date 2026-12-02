from django.contrib import admin

from notifications.models import Device, Notification, NotificationDispatch


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("installation_id", "platform", "user", "guest_session", "enabled", "last_seen_at")
    search_fields = ("installation_id", "expo_push_token")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("title", "kind", "recipient_user", "recipient_guest", "push_status", "read_at", "created_at")
    list_filter = ("kind", "push_status")


@admin.register(NotificationDispatch)
class NotificationDispatchAdmin(admin.ModelAdmin):
    list_display = ("notification", "device", "status", "provider_id", "created_at")

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
