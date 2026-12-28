from django.conf import settings
from django.db import models

from common.storage import random_name
from common.models import BaseModel


class FileKind(models.TextChoices):
    MATERIAL = "material", "Material"
    ASSIGNMENT = "assignment", "Assignment"
    CERTIFICATE = "certificate", "Certificate"
    OTHER = "other", "Other"


class FileType(models.TextChoices):
    PDF = "pdf", "PDF"
    EXCEL = "excel", "Excel"
    POWERPOINT = "powerpoint", "PowerPoint"
    IMAGE = "image", "Image"


def subject_file_path(instance, filename):
    return random_name(f"subjects/{instance.subject_id}", filename)


class SubjectFile(BaseModel):
    subject = models.ForeignKey("subjects.Subject", on_delete=models.CASCADE, related_name="files")
    lecture = models.ForeignKey(
        "subjects.Lecture", null=True, blank=True, on_delete=models.SET_NULL, related_name="files"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=12, choices=FileKind.choices, default=FileKind.MATERIAL)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="certificates"
    )
    file = models.FileField(upload_to=subject_file_path, max_length=255)
    file_type = models.CharField(max_length=12, choices=FileType.choices)
    original_name = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind="certificate", recipient__isnull=False)
                | (~models.Q(kind="certificate") & models.Q(recipient__isnull=True)),
                name="certificate_has_recipient",
            )
        ]
        indexes = [models.Index(fields=["subject", "file_type"])]
