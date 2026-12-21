from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db.models.functions import Length

from .models import DemoUpload


class PrivateStorage(Storage):
    """No public URL. The normal menu and permission-checked proof views serve these bytes."""

    def _open(self, name, mode="rb"):
        if mode != "rb":
            raise ValueError("Use save() to write a demo upload.")
        try:
            return ContentFile(bytes(DemoUpload.objects.get(pk=name).content), name=name)
        except DemoUpload.DoesNotExist:
            raise FileNotFoundError(name) from None

    def _save(self, name, content):
        content.seek(0)
        DemoUpload.objects.create(name=name, content=content.read())
        return name

    def exists(self, name):
        return DemoUpload.objects.filter(pk=name).exists()

    def size(self, name):
        return DemoUpload.objects.values_list(Length("content"), flat=True).get(pk=name)

    def delete(self, name):
        DemoUpload.objects.filter(pk=name).delete()
