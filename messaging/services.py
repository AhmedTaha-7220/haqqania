from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from audit.services import record
from common.exceptions import ApiError
from enrollments.models import EnrollmentStatus

from .models import Audience, EmailMessage, EmailRecipient


@transaction.atomic
def send_message(sender, subject, key, *, audience, title, body, lecture=None, recipient_ids=None):
    """Create a message and queue one email per student. Returns the original
    message when the key was already used."""
    User.objects.select_for_update().get(pk=sender.pk)  # One send at a time per person.
    existing = EmailMessage.objects.filter(sender=sender, idempotency_key=key).first()
    if existing:
        return existing

    since = timezone.now() - timedelta(days=1)
    if EmailMessage.objects.filter(sender=sender, created_at__gt=since).count() >= settings.MESSAGES_PER_DAY:
        raise ApiError(
            "daily_message_limit", f"You can send up to {settings.MESSAGES_PER_DAY} messages a day.", 429
        )

    students = User.objects.filter(
        enrollments__subject=subject, enrollments__status=EnrollmentStatus.ACTIVE
    ).order_by("id")
    if audience == Audience.SELECTED:
        ids = set(recipient_ids or [])
        students = students.filter(pk__in=ids)
        if len(students) != len(ids):
            message = "Every recipient must be an active student of this subject."
            raise ApiError("invalid_recipients", message, fields={"recipient_ids": [message]})
    students = list(students)
    if not students:
        raise ApiError("no_recipients", "There is nobody to send this to.")

    message = EmailMessage.objects.create(
        sender=sender,
        subject=subject,
        lecture=lecture,
        audience=audience,
        title=title,
        body=body,
        idempotency_key=key,
    )
    EmailRecipient.objects.bulk_create(
        [EmailRecipient(message=message, student=student, email=student.email) for student in students]
    )
    record(sender, "message.sent", message, title=subject.title, audience=audience, recipients=len(students))

    from .tasks import send_all

    transaction.on_commit(lambda: send_all.delay(str(message.pk)))
    return message
