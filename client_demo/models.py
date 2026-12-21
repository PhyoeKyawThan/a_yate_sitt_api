from django.db import models


class DemoUpload(models.Model):
    """Small test files stored transactionally with the demo's private data."""

    name = models.CharField(max_length=255, primary_key=True)
    content = models.BinaryField()
