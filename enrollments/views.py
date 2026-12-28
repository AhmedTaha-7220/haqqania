from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role
from common.listing import Group, ListViewSet, choice_group
from common.permissions import IsAdmin, IsStudent
from subjects.selectors import get_managed_subject, get_visible_subject

from . import services
from .filters import EnrollmentFilter, StudentFilter
from .models import Enrollment, EnrollmentStatus
from .serializers import (
    AddStudentsSerializer,
    EnrollmentSerializer,
    MyEnrollmentSerializer,
    NoteSerializer,
    SubjectStudentSerializer,
)


@extend_schema(tags=["enrollment"])
class SubscribeView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(request=None, responses={201: MyEnrollmentSerializer})
    def post(self, request, slug):
        enrollment = services.subscribe(request.user, get_visible_subject(request.user, slug))
        return Response(MyEnrollmentSerializer(enrollment).data, status=201)


@extend_schema(tags=["enrollment"])
class LeaveView(APIView):
    permission_classes = [IsStudent]

    @extend_schema(request=None, responses={204: None})
    def post(self, request, slug):
        services.leave(request.user, get_visible_subject(request.user, slug))
        return Response(status=204)


@extend_schema_view(
    create=extend_schema(request=AddStudentsSerializer, responses={201: SubjectStudentSerializer(many=True)}),
    destroy=extend_schema(responses={204: None}),
)
@extend_schema(tags=["enrollment"])
class SubjectStudentViewSet(ListViewSet):
    serializer_class = SubjectStudentSerializer
    filterset_class = StudentFilter
    search_fields = ["student__full_name", "student__email"]
    ordering_fields = {"full_name": "student__full_name", "activated_at": "activated_at"}
    default_ordering = ("student__full_name",)
    groups = {"status": choice_group("status", EnrollmentStatus, admin_only=True)}
    queryset = Enrollment.objects.none()

    def get_permissions(self):
        return super().get_permissions() if self.action == "list" else [IsAdmin()]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        subject = get_managed_subject(self.request.user, self.kwargs["slug"])
        students = Enrollment.objects.filter(subject=subject).select_related("student__profile")
        if self.request.user.role != Role.ADMIN or "status" not in self.request.query_params:
            if not (self.request.user.role == Role.ADMIN and self.request.query_params.get("group_by")):
                students = students.filter(status=EnrollmentStatus.ACTIVE)
        return students

    def create(self, request, slug):
        subject = get_visible_subject(request.user, slug)
        serializer = AddStudentsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        added = services.add_students(request.user, subject, serializer.validated_data["student_ids"])
        return Response(self.get_serializer(added, many=True).data, status=201)

    def destroy(self, request, slug, user_id):
        services.remove_student(request.user, get_visible_subject(request.user, slug), user_id)
        return Response(status=204)


@extend_schema(tags=["enrollment"])
class EnrollmentViewSet(ListViewSet):
    permission_classes = [IsAdmin]
    serializer_class = EnrollmentSerializer
    filterset_class = EnrollmentFilter
    search_fields = ["student__full_name", "student__email", "subject__title"]
    ordering_fields = {"created_at": "created_at", "activated_at": "activated_at"}
    groups = {
        "status": choice_group("status", EnrollmentStatus),
        "subject": Group("subject__slug", label="subject__title"),
    }
    queryset = Enrollment.objects.select_related("student__profile", "subject")

    def decide(self, request, pk, decision):
        get_object_or_404(Enrollment, pk=pk)
        serializer = NoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        enrollment = decision(request.user, pk, serializer.validated_data.get("note"))
        return Response(self.get_serializer(enrollment).data)

    @extend_schema(request=NoteSerializer, responses=EnrollmentSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk):
        return self.decide(request, pk, services.approve)

    @extend_schema(request=NoteSerializer, responses=EnrollmentSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk):
        return self.decide(request, pk, services.reject)
