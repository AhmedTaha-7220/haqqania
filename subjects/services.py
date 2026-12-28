from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.models import Role, User, UserStatus
from audit.services import record
from common.exceptions import ApiError, conflict
from common.files import delete_after_commit

from .models import Lecture, LectureStatus, Subject, SubjectStatus
from .selectors import with_end

PUBLISH_MESSAGE = "This is required before publishing."


def missing_for_publish(subject):
    names = ("title", "short_description", "description", "learning_outcomes")
    return {name: [PUBLISH_MESSAGE] for name in names if not getattr(subject, name)}


@transaction.atomic
def publish(actor, subject):
    subject = Subject.objects.select_for_update().get(pk=subject.pk)
    if subject.status == SubjectStatus.PUBLISHED:
        raise conflict("invalid_status", "This subject is already published.")
    missing = missing_for_publish(subject)
    if subject.teacher_id is None:
        missing["teacher"] = [PUBLISH_MESSAGE]
    if missing:
        raise ValidationError(missing)
    subject.status = SubjectStatus.PUBLISHED
    subject.save(update_fields=["status", "updated_at"])
    record(actor, "subject.published", subject, title=subject.title)


@transaction.atomic
def archive(actor, subject):
    subject = Subject.objects.select_for_update().get(pk=subject.pk)
    if subject.status == SubjectStatus.ARCHIVED:
        raise conflict("invalid_status", "This subject is already archived.")
    subject.status = SubjectStatus.ARCHIVED
    subject.save(update_fields=["status", "updated_at"])
    record(actor, "subject.archived", subject, title=subject.title)


@transaction.atomic
def delete_subject(actor, subject):
    subject = Subject.objects.select_for_update().get(pk=subject.pk)
    if subject.status != SubjectStatus.DRAFT or subject.enrollments.exists():
        raise conflict("subject_not_deletable", "Only a draft without students can be deleted. Archive it instead.")
    record(actor, "subject.deleted", subject, title=subject.title)
    delete_after_commit(subject.cover_image, *[item.file for item in subject.files.all()])
    subject.delete()


@transaction.atomic
def assign_teacher(actor, subject, teacher_id):
    """Give a subject its teacher, replacing any current one."""
    taken = conflict("teacher_already_assigned", "This teacher already has a subject.")
    # Locking the teacher makes simultaneous assignments wait for each other;
    # the unique column is the final guarantee.
    teacher = User.objects.select_for_update().filter(pk=teacher_id, role=Role.TEACHER).first()
    if teacher is None or teacher.status != UserStatus.ACTIVE:
        message = "Choose an active teacher."
        raise ApiError("validation_error", message, fields={"teacher_id": [message]})
    current = Subject.objects.filter(teacher=teacher).first()
    if current and current.pk != subject.pk:
        raise taken
    subject = Subject.objects.select_for_update().get(pk=subject.pk)
    previous = subject.teacher_id
    if previous == teacher.pk:
        return
    subject.teacher = teacher
    try:
        with transaction.atomic():
            subject.save(update_fields=["teacher", "updated_at"])
    except IntegrityError as exc:
        raise taken from exc
    record(
        actor,
        "subject.teacher_assigned",
        subject,
        title=subject.title,
        teacher_id=str(teacher.pk),
        previous_teacher_id=str(previous) if previous else None,
    )


@transaction.atomic
def unassign_teacher(actor, subject):
    subject = Subject.objects.select_for_update().get(pk=subject.pk)
    if subject.teacher_id is None:
        return
    previous, subject.teacher = subject.teacher_id, None
    subject.save(update_fields=["teacher", "updated_at"])
    record(actor, "subject.teacher_removed", subject, title=subject.title, previous_teacher_id=str(previous))


@transaction.atomic
def save_lecture(subject, data, lecture=None):
    """Create or edit a lecture, keeping the subject's timetable free of overlaps."""
    Subject.objects.select_for_update().get(pk=subject.pk)
    moved = lecture is None or data.get("starts_at", lecture.starts_at) != lecture.starts_at
    if moved and data["starts_at"] <= timezone.now():
        raise ValidationError({"starts_at": ["The lecture must start in the future."]})
    if lecture is None:
        lecture = Lecture(subject=subject)
        if not data.get("lecturer_name"):
            data["lecturer_name"] = subject.teacher.full_name if subject.teacher else ""
    for name, value in data.items():
        setattr(lecture, name, value)
    if not lecture.lecturer_name:
        raise ValidationError({"lecturer_name": ["Enter the lecturer's name."]})

    if lecture.status != LectureStatus.CANCELLED:
        ends_at = lecture.starts_at + timedelta(minutes=lecture.duration_minutes)
        clash = with_end(
            Lecture.objects.filter(subject=subject, status=LectureStatus.SCHEDULED).exclude(pk=lecture.pk)
        ).filter(starts_at__lt=ends_at, ends_at__gt=lecture.starts_at)
        if clash.exists():
            raise conflict("lecture_overlap", "Another lecture is scheduled at this time.")
    lecture.save()
    return lecture


@transaction.atomic
def cancel_lecture(lecture):
    lecture = Lecture.objects.select_for_update().get(pk=lecture.pk)
    if lecture.status == LectureStatus.CANCELLED:
        raise conflict("invalid_status", "This lecture is already cancelled.")
    lecture.status = LectureStatus.CANCELLED
    lecture.save(update_fields=["status", "updated_at"])
    return lecture
