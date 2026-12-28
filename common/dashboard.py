from datetime import timedelta

from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role, User, UserStatus
from enrollments.models import Enrollment, EnrollmentStatus
from files.models import FileKind, SubjectFile
from files.serializers import SubjectFileSerializer
from messaging.serializers import EmailMessageSerializer
from messaging.views import MessageViewSet
from subjects.models import Lecture, LectureStatus, Subject, SubjectStatus
from subjects.selectors import my_lectures, with_counts, with_end
from subjects.serializers import LectureSerializer, SubjectListSerializer


class DashboardView(APIView):
    """A summary for the signed-in user's role."""

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["me"])
    def get(self, request):
        return Response(getattr(self, request.user.role)(request))

    def lectures(self, request, queryset, limit=5):
        now = timezone.now()
        queryset = queryset.filter(status=LectureStatus.SCHEDULED, ends_at__gt=now).order_by("starts_at", "id")
        context = {"request": request, "content_access": True, "can_manage": request.user.role != Role.STUDENT}
        return {
            "count": queryset.count(),
            "results": LectureSerializer(queryset[:limit], many=True, context=context).data,
        }

    def admin(self, request):
        now = timezone.now()
        zone = request.user.profile.tz
        first_day = now.astimezone(zone).date() - timedelta(days=6)
        midnight = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)
        per_day = dict(
            Enrollment.objects.filter(created_at__gte=midnight)
            .annotate(day=TruncDate("created_at", tzinfo=zone))
            .values_list("day")
            .annotate(Count("pk"))
        )
        days = [first_day + timedelta(days=offset) for offset in range(7)]
        active = Count("enrollments", filter=Q(enrollments__status=EnrollmentStatus.ACTIVE))
        popular = Subject.objects.annotate(students=active).filter(students__gt=0).order_by("-students", "title")[:6]
        users = User.objects.exclude(status=UserStatus.DELETED).order_by()
        return {
            "users_by_role": dict(users.values_list("role").annotate(Count("pk"))),
            "active_teachers": users.filter(role=Role.TEACHER, status=UserStatus.ACTIVE).count(),
            "teachers_pending_approval": users.filter(status=UserStatus.PENDING_APPROVAL).count(),
            "subjects_by_status": dict(Subject.objects.order_by().values_list("status").annotate(Count("pk"))),
            "subjects_without_teacher": Subject.objects.filter(teacher=None)
            .exclude(status=SubjectStatus.ARCHIVED)
            .count(),
            "pending_enrollments": Enrollment.objects.filter(status=EnrollmentStatus.PENDING).count(),
            "upcoming_lectures": self.lectures(request, with_end(Lecture.objects.select_related("subject"))),
            "new_enrollments_by_day": [{"date": day, "count": per_day.get(day, 0)} for day in days],
            "students_by_subject": [
                {"title": subject.title, "slug": subject.slug, "count": subject.students} for subject in popular
            ],
        }

    def teacher(self, request):
        user = request.user
        subject = with_counts(Subject.objects.filter(teacher=user), user).first()
        view = MessageViewSet(request=request, kwargs={}, format_kwarg=None)
        messages = view.get_queryset().order_by("-created_at", "id")[:5]
        return {
            "subject": SubjectListSerializer(subject, context={"request": request}).data if subject else None,
            "students_count": subject.students_count if subject else 0,
            "files_count": SubjectFile.objects.filter(subject=subject).count() if subject else 0,
            "upcoming_lectures": self.lectures(request, my_lectures(user)),
            "recent_messages": EmailMessageSerializer(messages, many=True).data,
        }

    def student(self, request):
        user = request.user
        result = {}
        for name, status in (("active", EnrollmentStatus.ACTIVE), ("pending", EnrollmentStatus.PENDING)):
            mine = user.enrollments.filter(status=status).values("subject")
            subjects = with_counts(Subject.objects.filter(status=SubjectStatus.PUBLISHED, pk__in=mine), user)
            result[f"{name}_subjects"] = SubjectListSerializer(
                subjects.order_by("title", "id"), many=True, context={"request": request}
            ).data
        files = (
            SubjectFile.objects.filter(
                subject__status=SubjectStatus.PUBLISHED,
                subject__in=user.enrollments.filter(status=EnrollmentStatus.ACTIVE).values("subject"),
            )
            .filter(~Q(kind=FileKind.CERTIFICATE) | Q(recipient=user))
            .select_related("subject", "lecture", "recipient")
            .order_by("-created_at", "id")[:5]
        )
        return {
            **result,
            "upcoming_lectures": self.lectures(request, my_lectures(user)),
            "recent_files": SubjectFileSerializer(files, many=True).data,
        }
