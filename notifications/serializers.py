from rest_framework import serializers

from notifications.models import Device, Notification


class DeviceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Device
        fields = ("id", "platform", "installation_id", "enabled", "last_seen_at")


class DeviceRegisterSerializer(serializers.Serializer):
    platform = serializers.ChoiceField(choices=Device.Platform.values)
    installation_id = serializers.CharField(max_length=64)
    expo_push_token = serializers.CharField(max_length=255, required=False, allow_blank=True)
    enabled = serializers.BooleanField(required=False, default=True)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ("id", "title", "body", "kind", "data", "push_status", "read_at", "created_at")
