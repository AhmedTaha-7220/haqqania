"""Who can see what. Every endpoint uses these rules."""

from datetime import timedelta

from django.db.models import (
    CharField,
    Count,
    DateTimeField,
    DurationField,
    ExpressionWrapper,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce
from django.http import Http404
from django.utils import timezone

from accounts.models import Role
from common.exceptions import ApiError
from enrollments.models import Enrollment, EnrollmentStatus

from .models import Lecture, LectureStatus, Subject, SubjectStatus, TimeState


def can_view_content(user, subject) -> bool:
    """The one rule for lecture links and files."""
    if not user.is_authenticated or not user.is_active:
        return False
    if user.role == Role.ADMIN:
        return True
    if user.role == Role.TEACHER:
        return subject.teacher_id == user.id
    return subject.status == SubjectStatus.PUBLISHED and (
        subject.is_free or enrollment_status(user, subject) == EnrollmentStatus.ACTIVE
    )


def can_manage(user, subject) -> bool:
    return user.is_authenticated and (
        user.role == Role.ADMIN or (user.role == Role.TEACHER and subject.teacher_id == user.id)
    )


def enrollment_status(user, subject):
    if not user.is_authenticated or user.role != Role.STUDENT:
        return None
    if hasattr(subject, "viewer_enrollment_status"):  # Annotated by lists.
        return subject.viewer_enrollment_status
    return subject.enrollments.filter(student=user).values_list("status", flat=True).first()


def visible_filter(user, prefix=""):
    published = Q(**{f"{prefix}status": SubjectStatus.PUBLISHED})
    if not user.is_authenticated:
        return published
    if user.role == Role.ADMIN:
        return Q()
    if user.role == Role.TEACHER:
        return published | Q(**{f"{prefix}teacher": user})
    return published


def count_subquery(queryset):
    """Count related rows without joins, so several counts can be combined."""
    counted = queryset.order_by().values("subject").annotate(total=Count("pk")).values("total")
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)


def with_counts(queryset, user):
    status = None
    if user.is_authenticated and user.role == Role.STUDENT:
        status = Enrollment.objects.filter(subject=OuterRef("pk"), student=user).values("status")[:1]
    return queryset.select_related("category", "teacher__profile").annotate(
        students_count=count_subquery(
            Enrollment.objects.filter(subject=OuterRef("pk"), status=EnrollmentStatus.ACTIVE)
        ),
        lectures_count=count_subquery(
            Lecture.objects.filter(subject=OuterRef("pk"), status=LectureStatus.SCHEDULED)
        ),
        viewer_enrollment_status=(
            Subquery(status) if status is not None else Value(None, output_field=CharField())
        ),
    )


def visible_subjects(user):
    return with_counts(Subject.objects.filter(visible_filter(user)), user)


def get_visible_subject(user, slug):
    """404 for anything the user may not know exists."""
    subject = visible_subjects(user).filter(slug=slug).first()
    if subject is None:
        raise Http404
    return subject


def get_managed_subject(user, slug):
    """404 if hidden, 403 if visible but not theirs."""
    subject = get_visible_subject(user, slug)
    if not can_manage(user, subject):
        raise forbidden()
    return subject


def forbidden():
    return ApiError("permission_denied", "You are not allowed to do this.", 403)


def subjects_of(user):
    """The "subscribed subjects" shown on a profile."""
    if user.role == Role.STUDENT:
        return Subject.objects.filter(
            status=SubjectStatus.PUBLISHED,
            enrollments__student=user,
            enrollments__status=EnrollmentStatus.ACTIVE,
        ).order_by("title", "id")
    if user.role == Role.TEACHER:
        return Subject.objects.filter(teacher=user)
    return Subject.objects.none()  # Admins already have access to everything.


# --- Lectures -----------------------------------------------------------------------


def with_end(queryset):
    length = ExpressionWrapper(F("duration_minutes") * Value(timedelta(minutes=1)), DurationField())
    return queryset.annotate(ends_at=ExpressionWrapper(F("starts_at") + length, DateTimeField()))


def time_state_filter(states):
    now = timezone.now()
    rules = {
        TimeState.UPCOMING: Q(starts_at__gt=now),
        TimeState.LIVE: Q(starts_at__lte=now, ends_at__gt=now),
        TimeState.PAST: Q(ends_at__lte=now),
    }
    query = Q()
    for state in states:
        query |= rules[state]
    return query


def time_state(lecture):
    now = timezone.now()
    if lecture.starts_at > now:
        return TimeState.UPCOMING
    if lecture.starts_at + timedelta(minutes=lecture.duration_minutes) > now:
        return TimeState.LIVE
    return TimeState.PAST


def my_lectures(user):
    lectures = with_end(Lecture.objects.select_related("subject"))
    if user.role == Role.TEACHER:
        return lectures.filter(subject__teacher=user)
    return lectures.filter(
        subject__status=SubjectStatus.PUBLISHED,
        subject__in=Enrollment.objects.filter(student=user, status=EnrollmentStatus.ACTIVE).values("subject"),
    )
