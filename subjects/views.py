from django.db import transaction
from django.db.models import OuterRef
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from accounts.models import Role
from accounts.views import ImageUploadView
from audit.services import record
from common.listing import Group, ListViewSet, bool_group, choice_group, month_group
from common.permissions import IsAdmin, IsStudentOrTeacher
from enrollments.models import EnrollmentStatus
from enrollments.services import activate_waiting_students
from files.models import FileKind, SubjectFile

from . import services
from .filters import LectureFilter, SubjectFilter
from .models import Category, Lecture, LectureStatus, Level, Subject, SubjectStatus
from .selectors import (
    can_manage,
    can_view_content,
    count_subquery,
    forbidden,
    get_managed_subject,
    get_visible_subject,
    my_lectures,
    visible_filter,
    visible_subjects,
    with_counts,
    with_end,
)
from .serializers import (
    AssignTeacherSerializer,
    CategorySerializer,
    CoverSerializer,
    LectureSerializer,
    MySubjectSerializer,
    SubjectDetailSerializer,
    SubjectListSerializer,
    SubjectWriteSerializer,
)

TEACHER_FIELDS = {"description", "learning_outcomes"}


@extend_schema(tags=["categories"])
class CategoryViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, GenericViewSet
):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_permissions(self):
        return [AllowAny()] if self.action == "list" else [IsAdmin()]


SUBJECT_GROUPS = {
    "category": Group("category__slug", label="category__name"),
    "level": choice_group("level", Level),
    "language": Group("language"),
    "is_free": bool_group("is_free", "Free", "Paid"),
    "status": choice_group("status", SubjectStatus, admin_only=True),
}


@extend_schema_view(
    create=extend_schema(request=SubjectWriteSerializer, responses={201: SubjectDetailSerializer}),
    retrieve=extend_schema(responses=SubjectDetailSerializer),
    partial_update=extend_schema(
        request=SubjectWriteSerializer(partial=True), responses=SubjectDetailSerializer
    ),
    destroy=extend_schema(responses={204: None}),
)
@extend_schema(tags=["subjects"])
class SubjectViewSet(ListViewSet):
    serializer_class = SubjectListSerializer
    filterset_class = SubjectFilter
    search_fields = ["title", "code", "short_description", "teacher__full_name"]
    ordering_fields = {
        "title": "title",
        "price": "price",
        "created_at": "created_at",
        "start_date": "start_date",
        "students_count": "students_count",
    }
    groups = SUBJECT_GROUPS
    queryset = Subject.objects.none()
    lookup_field = "slug"
    lookup_value_converter = "str"

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        if self.action == "partial_update":
            return [permission() for permission in APIView.permission_classes]
        return [IsAdmin()]

    def get_queryset(self):
        return visible_subjects(self.request.user)

    def detail_response(self, slug, status=200):
        subject = get_visible_subject(self.request.user, slug)
        return Response(SubjectDetailSerializer(subject, context={"request": self.request}).data, status=status)

    def retrieve(self, request, slug):
        return self.detail_response(slug)

    @transaction.atomic
    def create(self, request):
        serializer = SubjectWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        subject = serializer.save(created_by=request.user)
        record(request.user, "subject.created", subject, title=subject.title)
        return self.detail_response(subject.slug, status=201)

    @transaction.atomic
    def partial_update(self, request, slug):
        subject = get_managed_subject(request.user, slug)
        if request.user.role == Role.TEACHER and set(request.data) - TEACHER_FIELDS:
            raise forbidden()
        subject = Subject.objects.select_for_update().get(pk=subject.pk)
        was_free = subject.is_free
        serializer = SubjectWriteSerializer(subject, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        subject = serializer.save()
        if subject.is_free and not was_free:
            activate_waiting_students(request.user, subject)
        return self.detail_response(slug)

    def destroy(self, request, slug):
        services.delete_subject(request.user, get_visible_subject(request.user, slug))
        return Response(status=204)


class SubjectActionView(APIView):
    permission_classes = [IsAdmin]

    def reply(self, request, slug):
        subject = get_visible_subject(request.user, slug)
        return Response(SubjectDetailSerializer(subject, context={"request": request}).data)


@extend_schema(tags=["subjects"])
class PublishView(SubjectActionView):
    @extend_schema(request=None, responses=SubjectDetailSerializer)
    def post(self, request, slug):
        services.publish(request.user, get_visible_subject(request.user, slug))
        return self.reply(request, slug)


@extend_schema(tags=["subjects"])
class ArchiveView(SubjectActionView):
    @extend_schema(request=None, responses=SubjectDetailSerializer)
    def post(self, request, slug):
        services.archive(request.user, get_visible_subject(request.user, slug))
        return self.reply(request, slug)


@extend_schema(tags=["subjects"])
class SubjectTeacherView(SubjectActionView):
    @extend_schema(request=AssignTeacherSerializer, responses=SubjectDetailSerializer)
    def put(self, request, slug):
        subject = get_visible_subject(request.user, slug)
        serializer = AssignTeacherSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.assign_teacher(request.user, subject, serializer.validated_data["teacher_id"])
        return self.reply(request, slug)

    @extend_schema(responses={204: None})
    def delete(self, request, slug):
        services.unassign_teacher(request.user, get_visible_subject(request.user, slug))
        return Response(status=204)


@extend_schema(tags=["subjects"])
class CoverView(ImageUploadView):
    permission_classes = [IsAdmin]

    @extend_schema(request=CoverSerializer, responses=SubjectDetailSerializer)
    def put(self, request, slug):
        subject = get_object_or_404(Subject, slug=slug)
        self.replace(subject, "cover_image", self.read_image(request, "cover"))
        subject = get_visible_subject(request.user, slug)
        return Response(SubjectDetailSerializer(subject, context={"request": request}).data)

    @extend_schema(responses={204: None})
    def delete(self, request, slug):
        self.replace(get_object_or_404(Subject, slug=slug), "cover_image", None)
        return Response(status=204)


# --- Lectures ------------------------------------------------------------------------


class LectureListViewSet(ListViewSet):
    serializer_class = LectureSerializer
    filterset_class = LectureFilter
    search_fields = ["title", "lecturer_name"]
    ordering_fields = {"starts_at": "starts_at", "title": "title"}
    default_ordering = ("starts_at",)
    groups = {
        "subject": Group("subject__slug", label="subject__title"),
        "month": month_group("starts_at"),
        "status": choice_group("status", LectureStatus),
    }
    queryset = Lecture.objects.none()


@extend_schema_view(create=extend_schema(responses={201: LectureSerializer}))
@extend_schema(tags=["lectures"])
class SubjectLectureViewSet(LectureListViewSet):
    def get_permissions(self):
        if self.action == "list":
            return [AllowAny()]
        return super().get_permissions()

    @property
    def subject(self):
        if not hasattr(self, "_subject"):
            self._subject = get_visible_subject(self.request.user, self.kwargs["slug"])
        return self._subject

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        return with_end(Lecture.objects.filter(subject=self.subject).select_related("subject"))

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context["content_access"] = can_view_content(self.request.user, self.subject)
            context["can_manage"] = can_manage(self.request.user, self.subject)
        return context

    def create(self, request, slug):
        subject = get_managed_subject(request.user, slug)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        lecture = services.save_lecture(subject, dict(serializer.validated_data))
        return Response(self.get_serializer(lecture).data, status=201)


@extend_schema(tags=["me"])
class MyLecturesViewSet(LectureListViewSet):
    permission_classes = [IsStudentOrTeacher]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        return my_lectures(self.request.user)

    def get_serializer_context(self):
        return {
            **super().get_serializer_context(),
            "content_access": True,
            "can_manage": getattr(self.request.user, "role", None) == Role.TEACHER,
        }


@extend_schema(tags=["lectures"])
class LectureView(APIView):
    def find(self, request, pk, manage=False):
        lecture = (
            Lecture.objects.filter(visible_filter(request.user, "subject__"), pk=pk)
            .select_related("subject__teacher")
            .first()
        )
        if lecture is None:
            raise Http404
        allowed = can_manage if manage else can_view_content
        if not allowed(request.user, lecture.subject):
            raise forbidden()
        return lecture

    def reply(self, request, lecture):
        context = {
            "request": request,
            "content_access": True,
            "can_manage": can_manage(request.user, lecture.subject),
        }
        return Response(LectureSerializer(lecture, context=context).data)

    @extend_schema(responses=LectureSerializer)
    def get(self, request, pk):
        return self.reply(request, self.find(request, pk))

    @extend_schema(request=LectureSerializer(partial=True), responses=LectureSerializer)
    def patch(self, request, pk):
        lecture = self.find(request, pk, manage=True)
        serializer = LectureSerializer(lecture, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        lecture = services.save_lecture(lecture.subject, dict(serializer.validated_data), lecture)
        return self.reply(request, lecture)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.find(request, pk, manage=True).delete()
        return Response(status=204)


class CancelLectureView(LectureView):
    http_method_names = ["post", "options"]

    @extend_schema(request=None, responses=LectureSerializer, tags=["lectures"])
    def post(self, request, pk):
        return self.reply(request, services.cancel_lecture(self.find(request, pk, manage=True)))


# --- My subjects ------------------------------------------------------------------------


@extend_schema(tags=["me"])
class MySubjectsViewSet(ListViewSet):
    permission_classes = [IsStudentOrTeacher]
    serializer_class = MySubjectSerializer
    filterset_class = SubjectFilter
    search_fields = SubjectViewSet.search_fields
    ordering_fields = SubjectViewSet.ordering_fields
    groups = SUBJECT_GROUPS
    queryset = Subject.objects.none()

    def get_queryset(self):
        user = self.request.user
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        if user.role == Role.TEACHER:
            subjects = Subject.objects.filter(teacher=user)
        else:
            mine = user.enrollments.filter(status__in=[EnrollmentStatus.ACTIVE, EnrollmentStatus.PENDING])
            subjects = Subject.objects.filter(status=SubjectStatus.PUBLISHED, pk__in=mine.values("subject"))
        files = SubjectFile.objects.filter(subject=OuterRef("pk"))
        if user.role == Role.STUDENT:
            files = files.exclude(kind=FileKind.CERTIFICATE)
        upcoming = Lecture.objects.filter(
            subject=OuterRef("pk"), status=LectureStatus.SCHEDULED, starts_at__gt=timezone.now()
        )
        return with_counts(subjects, user).annotate(
            files_count=count_subquery(files), upcoming_lectures_count=count_subquery(upcoming)
        )
