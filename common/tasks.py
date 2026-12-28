from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.core.files.storage import storages
from django.core.management import call_command
from django.utils import timezone

from .mail import build_system_email

RETRY_DELAYS = (30, 120, 480)


@shared_task(bind=True, max_retries=len(RETRY_DELAYS))
def deliver_system_email(self, name, to, context):
    if not settings.EMAIL_HOST:
        raise RuntimeError("EMAIL_HOST is not configured; the email was not sent.")
    try:
        build_system_email(name, to, context).send()
    except OSError as exc:  # Covers connection problems and every SMTP error.
        if self.request.retries >= self.max_retries:
            raise RuntimeError(f"Could not send '{name}' email: {type(exc).__name__}") from None
        # Repeat argsrepr so a retry does not reveal the arguments either.
        raise self.retry(
            exc=RuntimeError(type(exc).__name__),
            countdown=RETRY_DELAYS[self.request.retries],
            argsrepr="(hidden)",
        ) from None


@shared_task
def daily_cleanup():
    from accounts.models import OtpCode, User, UserStatus

    now = timezone.now()
    OtpCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    User.objects.filter(
        status=UserStatus.PENDING_VERIFICATION,
        created_at__lt=now - settings.UNVERIFIED_ACCOUNT_LIFETIME,
    ).delete()
    call_command("flushexpiredtokens")
    delete_orphan_files()


def delete_orphan_files(older_than=timedelta(days=1)):
    """Remove stored files that no database row points to."""
    from accounts.models import Profile, ProfileFile
    from files.models import SubjectFile
    from subjects.models import Subject

    sources = {
        "default": [(SubjectFile, "file"), (ProfileFile, "file")],
        "public": [(Profile, "avatar"), (Subject, "cover_image")],
    }
    cutoff = timezone.now() - older_than
    deleted = 0
    for alias, columns in sources.items():
        storage = storages[alias]
        known = set()
        for model, column in columns:
            known.update(model.objects.exclude(**{column: ""}).values_list(column, flat=True))
        for name in _walk(storage):
            # The age check protects uploads whose row is not committed yet.
            if name not in known and storage.get_modified_time(name) < cutoff:
                storage.delete(name)
                deleted += 1
    return deleted


def _walk(storage, folder=""):
    try:
        folders, names = storage.listdir(folder)
    except FileNotFoundError:
        return
    prefix = f"{folder}/" if folder else ""
    for name in names:
        if name:
            yield prefix + name
    for child in folders:
        yield from _walk(storage, prefix + child)
