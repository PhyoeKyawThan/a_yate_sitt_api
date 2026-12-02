from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from notifications.models import Device, Notification
from notifications.serializers import DeviceRegisterSerializer, DeviceSerializer, NotificationSerializer
from notifications.services import mark_read


def _principal(request):
    user = request.user
    if getattr(user, "is_guest", False):
        return None, user.guest_session
    return user, None


def _visible(request):
    user, guest = _principal(request)
    if guest is not None:
        return Notification.objects.filter(recipient_guest=guest)
    return Notification.objects.filter(recipient_user=user)


class DeviceRegisterView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = DeviceRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user, guest = _principal(request)
        enabled = data["enabled"]
        token = data.get("expo_push_token", "").strip() if enabled else ""
        if token:
            Device.objects.filter(expo_push_token=token).exclude(installation_id=data["installation_id"]).update(expo_push_token="")
        device, _created = Device.objects.update_or_create(
            installation_id=data["installation_id"],
            defaults={
                "user": user,
                "guest_session": guest,
                "platform": data["platform"],
                "expo_push_token": token,
                "enabled": enabled,
                "last_seen_at": timezone.now(),
            },
        )
        return Response(DeviceSerializer(device).data)


class NotificationListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        queryset = _visible(request)
        unread = queryset.filter(read_at__isnull=True).count()
        if request.query_params.get("unread") == "1":
            queryset = queryset.filter(read_at__isnull=True)
        return Response({"unread_count": unread, "results": NotificationSerializer(queryset[:50], many=True).data})


class NotificationReadView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        notification = _visible(request).filter(pk=pk).first()
        if notification is None:
            return Response({"code": "NOT_FOUND", "message": "Notification not found.", "details": {}}, status=404)
        mark_read(notification)
        return Response(NotificationSerializer(notification).data)


class NotificationReadAllView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        updated = _visible(request).filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response({"updated": updated})
