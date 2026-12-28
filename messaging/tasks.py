from email.utils import formataddr, parseaddr

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import override

from common.mail import build_message
from common.tasks import RETRY_DELAYS

from .models import EmailRecipient, RecipientStatus


@shared_task
def send_all(message_id):
    queued = EmailRecipient.objects.filter(message=message_id, status=RecipientStatus.QUEUED)
    for recipient_id in queued.values_list("pk", flat=True):
        send_one.delay(str(recipient_id))


def lecture_details(lecture, student):
    """Lecture times are shown in the student's own timezone."""
    zone = student.profile.tz
    with override("ar"):
        starts_at = date_format(lecture.starts_at.astimezone(zone), "l j F Y - H:i")
    details = [
        ("المحاضرة", lecture.title),
        ("الموعد", f"{starts_at} ({zone.key})"),
        ("المدة", f"{lecture.duration_minutes} دقيقة"),
        ("المحاضر", lecture.lecturer_name),
    ]
    if lecture.meeting_url:
        details.append(("رابط المحاضرة", lecture.meeting_url))
    return details


def build(recipient):
    message, sender = recipient.message, recipient.message.sender
    lecture = message.lecture
    name = f"{sender.full_name} - {settings.PLATFORM_NAME}" if sender else settings.PLATFORM_NAME
    name = " ".join(name.split())
    return build_message(
        subject=" ".join(message.title.split()),  # No line breaks: prevents header injection.
        lines=[f"مادة: {message.subject.title}", message.body],
        to=recipient.email,
        details=lecture_details(lecture, recipient.student) if lecture else None,
        button=("انضم للمحاضرة", lecture.meeting_url) if lecture and lecture.meeting_url else None,
        from_email=formataddr((name, parseaddr(settings.DEFAULT_FROM_EMAIL)[1])),
        reply_to=[sender.email] if sender else None,
    )


@shared_task(bind=True, max_retries=len(RETRY_DELAYS))
def send_one(self, recipient_id):
    failure = None
    with transaction.atomic():
        # The row lock and status check mean a repeated task never sends twice.
        recipient = (
            EmailRecipient.objects.select_for_update(of=("self",), skip_locked=True)
            .select_related("message__subject", "message__sender", "message__lecture", "student__profile")
            .filter(pk=recipient_id, status=RecipientStatus.QUEUED)
            .first()
        )
        if recipient is None:
            return
        if recipient.student is None or recipient.student.status == "deleted":
            _finish(recipient, RecipientStatus.FAILED, "The account was deleted.")
            return
        if not settings.EMAIL_HOST:
            _finish(recipient, RecipientStatus.FAILED, "Email is not configured on the server.")
            return
        try:
            build(recipient).send()
        except OSError as exc:  # Covers connection problems and every SMTP error.
            failure = type(exc).__name__
            if self.request.retries >= self.max_retries:
                _finish(recipient, RecipientStatus.FAILED, failure)
                return
        else:
            recipient.sent_at = timezone.now()
            _finish(recipient, RecipientStatus.SENT)
            return
    raise self.retry(exc=RuntimeError(failure), countdown=RETRY_DELAYS[self.request.retries])


def _finish(recipient, status, error=""):
    recipient.status, recipient.error = status, error
    recipient.save(update_fields=["status", "error", "sent_at", "updated_at"])
