"""Subscription rules. Every change locks the subject row first."""

from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User, UserStatus
from audit.services import record
from common.exceptions import ApiError, conflict
from common.mail import send_system_email

from .models import Enrollment, EnrollmentSource, EnrollmentStatus


def _lock_subject(subject_id):
    from subjects.models import Subject

    return Subject.objects.select_for_update().get(pk=subject_id)


def _has_place(subject):
    if subject.capacity is None:
        return True
    return subject.enrollments.filter(status=EnrollmentStatus.ACTIVE).count() < subject.capacity


@transaction.atomic
def activate_enrollment(enrollment, actor=None, note=None):
    """The only way an enrollment becomes active.

    A payment gateway can call this after a confirmed payment.
    """
    subject = _lock_subject(enrollment.subject_id)
    if not _has_place(subject):
        raise conflict("subject_full", "This subject is full.")
    now = timezone.now()
    enrollment.status = EnrollmentStatus.ACTIVE
    enrollment.activated_at = now
    if actor:
        enrollment.decided_by, enrollment.decided_at = actor, now
    if note is not None:
        enrollment.note = note
    enrollment.save()
    return enrollment


def _notify(name, enrollment):
    student, subject = enrollment.student, enrollment.subject
    send_system_email(name, student.email, name=student.full_name, subject=subject.title, slug=subject.slug)


def _audit(actor, action, enrollment):
    record(
        actor,
        action,
        enrollment,
        subject_id=str(enrollment.subject_id),
        student_id=str(enrollment.student_id),
        title=enrollment.subject.title,
    )


@transaction.atomic
def subscribe(student, subject):
    subject = _lock_subject(subject.pk)
    enrollment = Enrollment.objects.filter(student=student, subject=subject).first()
    if enrollment is None:
        enrollment = Enrollment(student=student, subject=subject)
    elif enrollment.status in (EnrollmentStatus.ACTIVE, EnrollmentStatus.PENDING):
        raise conflict("already_enrolled", "You have already subscribed to this subject.")
    was_removed = enrollment.status == EnrollmentStatus.REMOVED

    enrollment.source = EnrollmentSource.SELF
    enrollment.activated_at = None
    if not was_removed:
        # After a removal these stay set. leave() uses them to restore "removed",
        # so withdrawing the request does not become a way back into a free subject.
        enrollment.decided_by = enrollment.decided_at = None
        enrollment.note = ""
    if subject.is_free and not was_removed:
        return activate_enrollment(enrollment)
    enrollment.status = EnrollmentStatus.PENDING
    enrollment.save()
    return enrollment


@transaction.atomic
def leave(student, subject):
    enrollment = (
        Enrollment.objects.select_for_update()
        .filter(student=student, subject=subject, status__in=[EnrollmentStatus.ACTIVE, EnrollmentStatus.PENDING])
        .first()
    )
    if enrollment is None:
        raise conflict("not_enrolled", "You are not subscribed to this subject.")
    withdrawing_after_removal = enrollment.status == EnrollmentStatus.PENDING and enrollment.decided_at
    enrollment.status = EnrollmentStatus.REMOVED if withdrawing_after_removal else EnrollmentStatus.CANCELLED
    enrollment.save(update_fields=["status", "updated_at"])


@transaction.atomic
def add_students(actor, subject, student_ids):
    """Add several students at once: all of them or none."""
    from subjects.models import SubjectStatus

    subject = _lock_subject(subject.pk)
    if subject.status == SubjectStatus.ARCHIVED:
        raise conflict("subject_archived", "An archived subject accepts no new students.")
    ids = set(student_ids)
    students = list(User.objects.filter(pk__in=ids, role=Role.STUDENT, status=UserStatus.ACTIVE))
    if len(students) != len(ids):
        message = "Every ID must belong to an active student."
        raise ApiError("validation_error", message, fields={"student_ids": [message]})
    existing = {e.student_id: e for e in Enrollment.objects.filter(subject=subject, student__in=ids)}
    if any(e.status == EnrollmentStatus.ACTIVE for e in existing.values()):
        raise conflict("already_enrolled", "One or more students are already enrolled.")
    result = []
    for student in students:
        enrollment = existing.get(student.pk) or Enrollment(student=student, subject=subject)
        enrollment.student, enrollment.source = student, EnrollmentSource.ADMIN
        activate_enrollment(enrollment, actor)
        _audit(actor, "enrollment.added", enrollment)
        _notify("enrollment_added", enrollment)
        result.append(enrollment)
    return result


@transaction.atomic
def remove_student(actor, subject, student_id):
    enrollment = (
        Enrollment.objects.select_for_update(of=("self",))
        .select_related("student", "subject")
        .filter(
            subject=subject,
            student=student_id,
            status__in=[EnrollmentStatus.ACTIVE, EnrollmentStatus.PENDING],
        )
        .first()
    )
    if enrollment is None:
        raise ApiError("not_found", "This student is not enrolled.", 404)
    enrollment.status = EnrollmentStatus.REMOVED
    enrollment.decided_by, enrollment.decided_at = actor, timezone.now()
    enrollment.save()
    _audit(actor, "enrollment.removed", enrollment)
    _notify("enrollment_removed", enrollment)


def _lock_pending(enrollment_id):
    enrollment = Enrollment.objects.select_related("student", "subject").get(pk=enrollment_id)
    _lock_subject(enrollment.subject_id)  # Same lock order everywhere: subject, then enrollment.
    enrollment = (
        Enrollment.objects.select_for_update(of=("self",))
        .select_related("student", "subject")
        .get(pk=enrollment_id)
    )
    if enrollment.status != EnrollmentStatus.PENDING:
        raise conflict("invalid_status", "This request has already been decided.")
    return enrollment


@transaction.atomic
def approve(actor, enrollment_id, note=None):
    enrollment = _lock_pending(enrollment_id)
    activate_enrollment(enrollment, actor, note)
    _audit(actor, "enrollment.approved", enrollment)
    _notify("enrollment_approved", enrollment)
    return enrollment


@transaction.atomic
def reject(actor, enrollment_id, note=None):
    enrollment = _lock_pending(enrollment_id)
    enrollment.status = EnrollmentStatus.REJECTED
    enrollment.decided_by, enrollment.decided_at = actor, timezone.now()
    if note is not None:
        enrollment.note = note
    enrollment.save()
    _audit(actor, "enrollment.rejected", enrollment)
    _notify("enrollment_rejected", enrollment)
    return enrollment


@transaction.atomic
def activate_waiting_students(actor, subject):
    """A paid subject became free: let waiting students in, oldest first, while places last."""
    subject = _lock_subject(subject.pk)
    waiting = subject.enrollments.filter(status=EnrollmentStatus.PENDING).select_related("student", "subject")
    for enrollment in waiting.order_by("created_at", "id"):
        if not _has_place(subject):
            break
        activate_enrollment(enrollment, actor)
        _audit(actor, "enrollment.approved", enrollment)
        _notify("enrollment_approved", enrollment)
