from django.conf import settings
from django.db import models

from common.models import BaseModel


class EnrollmentStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    ACTIVE = "active", "Active"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"
    REMOVED = "removed", "Removed"


class EnrollmentSource(models.TextChoices):
    SELF = "self", "Self"
    ADMIN = "admin", "Admin"


class Enrollment(BaseModel):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments")
    subject = models.ForeignKey("subjects.Subject", on_delete=models.CASCADE, related_name="enrollments")
    status = models.CharField(max_length=10, choices=EnrollmentStatus.choices, default=EnrollmentStatus.PENDING)
    source = models.CharField(max_length=5, choices=EnrollmentSource.choices, default=EnrollmentSource.SELF)
    note = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["student", "subject"], name="enrollment_once_per_subject")]
        indexes = [models.Index(fields=["subject", "status"]), models.Index(fields=["student", "status"])]
