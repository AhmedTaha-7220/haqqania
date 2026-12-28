from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from common.exceptions import ApiError
from common.files import (
    PROFILE_EXTENSIONS,
    clean_image,
    delete_after_commit,
    download_link,
    reject_oversized_body,
    validate_upload,
)
from common.listing import Group, ListViewSet, choice_group
from common.permissions import IsAdmin
from common.throttling import UploadThrottle
from enrollments.models import Enrollment, EnrollmentStatus
from subjects.models import Subject

from . import serializers as s
from . import services
from .filters import UserFilter
from .models import ProfileFile, Role, User, UserStatus

UPLOAD_THROTTLES = [*APIView.throttle_classes, UploadThrottle]


class MeView(APIView):
    @extend_schema(responses=s.UserDetailSerializer, tags=["me"])
    def get(self, request):
        return Response(s.UserDetailSerializer(request.user, context={"request": request}).data)

    @extend_schema(request=s.UserDetailSerializer(partial=True), responses=s.UserDetailSerializer, tags=["me"])
    def patch(self, request):
        serializer = s.UserDetailSerializer(
            request.user, data=request.data, partial=True, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
        return Response(serializer.data)


class ImageUploadView(APIView):
    """PUT replaces an image field, DELETE clears it."""

    parser_classes = [MultiPartParser]
    throttle_classes = UPLOAD_THROTTLES

    def read_image(self, request, name):
        reject_oversized_body(request, settings.MAX_IMAGE_SIZE)
        upload = request.FILES.get(name)
        if upload is None:
            raise ApiError("validation_error", "Choose an image.", fields={name: ["Choose an image."]})
        return clean_image(upload)

    @transaction.atomic
    def replace(self, instance, field, image):
        old = getattr(instance, field)
        delete_after_commit(old)
        if image is None:
            setattr(instance, field, None)
        else:
            from django.core.files.base import File

            setattr(instance, field, File(image, name=image.name))
        instance.save()


class AvatarView(ImageUploadView):
    @extend_schema(request=s.AvatarSerializer, responses=s.UserDetailSerializer, tags=["me"])
    def put(self, request):
        self.replace(request.user.profile, "avatar", self.read_image(request, "avatar"))
        return Response(s.UserDetailSerializer(request.user, context={"request": request}).data)

    @extend_schema(responses={204: None}, tags=["me"])
    def delete(self, request):
        self.replace(request.user.profile, "avatar", None)
        return Response(status=204)


@extend_schema(tags=["me"])
class MyFilesViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, GenericViewSet
):
    serializer_class = s.ProfileFileSerializer
    parser_classes = [MultiPartParser, JSONParser]
    throttle_classes = UPLOAD_THROTTLES
    pagination_class = None
    filter_backends = []
    queryset = ProfileFile.objects.none()
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return ProfileFile.objects.filter(user=self.request.user)

    def create(self, request, *args, **kwargs):
        reject_oversized_body(request, settings.MAX_PROFILE_FILE_SIZE)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        meta = validate_upload(
            serializer.validated_data["file"], PROFILE_EXTENSIONS, settings.MAX_PROFILE_FILE_SIZE
        )
        with transaction.atomic():
            User.objects.select_for_update().get(pk=self.request.user.pk)
            if self.get_queryset().count() >= settings.MAX_PROFILE_FILES:
                raise ApiError("too_many_files", f"You can keep up to {settings.MAX_PROFILE_FILES} files.", 409)
            serializer.save(user=self.request.user, **meta)

    @transaction.atomic
    def perform_destroy(self, instance):
        delete_after_commit(instance.file)
        instance.delete()


class ProfileFileDownloadView(APIView):
    @extend_schema(responses=s.DownloadSerializer, tags=["files"])
    def get(self, request, pk):
        item = get_object_or_404(ProfileFile.objects.select_related("user"), pk=pk)
        if not can_view_user(request.user, item.user):
            raise Http404
        return Response(download_link(item.file, item.original_name, request))


def can_view_user(viewer, target):
    if viewer.role == Role.ADMIN or viewer.pk == target.pk:
        return True
    return (
        viewer.role == Role.TEACHER
        and Enrollment.objects.filter(
            student=target, subject__teacher=viewer, status=EnrollmentStatus.ACTIVE
        ).exists()
    )


@extend_schema_view(
    create=extend_schema(request=s.InviteSerializer, responses={201: s.AdminUserDetailSerializer}),
    retrieve=extend_schema(responses=s.AdminUserDetailSerializer),
    partial_update=extend_schema(
        request=s.AdminUserDetailSerializer(partial=True), responses=s.AdminUserDetailSerializer
    ),
    destroy=extend_schema(responses={204: None}),
)
@extend_schema(tags=["users"])
class UserViewSet(ListViewSet):
    permission_classes = [IsAdmin]
    serializer_class = s.UserListSerializer
    filterset_class = UserFilter
    search_fields = ["full_name", "email", "profile__phone"]
    ordering_fields = {"full_name": "full_name", "email": "email", "created_at": "created_at"}
    groups = {
        "role": choice_group("role", Role),
        "status": choice_group("status", UserStatus),
        "country": Group("profile__country"),
    }
    queryset = User.objects.all()

    def get_permissions(self):
        if self.action == "retrieve":  # Teachers may view their own active students.
            return [permission() for permission in APIView.permission_classes]
        return super().get_permissions()

    def get_queryset(self):
        active = Enrollment.objects.filter(status=EnrollmentStatus.ACTIVE).select_related("subject")
        return User.objects.select_related("profile", "subject").prefetch_related(
            Prefetch("enrollments", queryset=active, to_attr="active_enrollments")
        )

    def detail_response(self, user, status=200):
        user = User.objects.select_related("profile").get(pk=user.pk)
        admin = self.request.user.role == Role.ADMIN
        serializer = s.AdminUserDetailSerializer if admin else s.UserDetailSerializer
        return Response(serializer(user, context={"request": self.request}).data, status=status)

    def find(self, pk):
        return get_object_or_404(User.objects.select_related("profile"), pk=pk)

    def create(self, request):
        data = self.read(s.InviteSerializer)
        return self.detail_response(services.invite_user(request.user, **data), status=201)

    def retrieve(self, request, pk):
        user = self.find(pk)
        if not can_view_user(request.user, user):
            raise Http404
        return self.detail_response(user)

    def partial_update(self, request, pk):
        user = self.find(pk)
        if user.status == UserStatus.DELETED:
            raise Http404
        serializer = s.AdminUserDetailSerializer(
            user, data=request.data, partial=True, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            serializer.save()
        return self.detail_response(user)

    def destroy(self, request, pk):
        self.find(pk)
        services.delete_user(request.user, pk)
        return Response(status=204)

    def read(self, serializer_class):
        serializer = serializer_class(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    @extend_schema(request=s.ApproveSerializer, responses=s.AdminUserDetailSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk):
        self.find(pk)
        subject_id = self.read(s.ApproveSerializer).get("subject_id")
        subject = None
        if subject_id:
            subject = Subject.objects.filter(pk=subject_id).first()
            if subject is None:
                raise ApiError(
                    "validation_error", "Unknown subject.", fields={"subject_id": ["Unknown subject."]}
                )
        return self.detail_response(services.approve_teacher(request.user, pk, subject))

    @extend_schema(request=s.ReasonSerializer, responses=s.AdminUserDetailSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk):
        self.find(pk)
        return self.detail_response(services.reject_teacher(request.user, pk, **self.read(s.ReasonSerializer)))

    @extend_schema(request=s.ReasonSerializer, responses=s.AdminUserDetailSerializer)
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk):
        self.find(pk)
        return self.detail_response(services.suspend_user(request.user, pk, **self.read(s.ReasonSerializer)))

    @extend_schema(request=None, responses=s.AdminUserDetailSerializer)
    @action(detail=True, methods=["post"])
    def reactivate(self, request, pk):
        self.find(pk)
        return self.detail_response(services.reactivate_user(request.user, pk))

    @extend_schema(request=None, responses={202: s.MessageSerializer})
    @action(detail=True, methods=["post"], url_path="resend-invitation")
    def resend_invitation(self, request, pk):
        self.find(pk)
        services.resend_invitation(request.user, pk)
        return Response({"message": "A new invitation has been sent."}, status=202)
