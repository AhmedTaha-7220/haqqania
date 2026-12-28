from django.conf import settings
from django.core import signing
from django.core.files.storage import storages
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role
from accounts.serializers import DownloadSerializer
from accounts.views import UPLOAD_THROTTLES
from audit.services import record
from common.exceptions import ApiError
from common.files import (
    DOWNLOAD_SALT,
    FILE_TYPES,
    SUBJECT_EXTENSIONS,
    delete_after_commit,
    download_link,
    reject_oversized_body,
    validate_upload,
)
from common.listing import Group, ListViewSet, choice_group
from common.permissions import IsStudent
from subjects.selectors import (
    can_manage,
    can_view_content,
    forbidden,
    get_managed_subject,
    get_visible_subject,
    visible_filter,
)

from .filters import SubjectFileFilter
from .models import FileKind, FileType, SubjectFile
from .serializers import FileEditSerializer, FileUploadSerializer, SubjectFileSerializer


class FileListViewSet(ListViewSet):
    serializer_class = SubjectFileSerializer
    filterset_class = SubjectFileFilter
    search_fields = ["title", "original_name"]
    ordering_fields = {"title": "title", "created_at": "created_at", "size_bytes": "size_bytes"}
    groups = {
        "file_type": choice_group("file_type", FileType),
        "kind": choice_group("kind", FileKind),
        "lecture": Group("lecture__id", label="lecture__title"),
    }
    queryset = SubjectFile.objects.none()


@extend_schema_view(create=extend_schema(request=FileUploadSerializer, responses={201: SubjectFileSerializer}))
@extend_schema(tags=["files"])
class SubjectFileViewSet(FileListViewSet):
    parser_classes = [MultiPartParser]
    throttle_classes = UPLOAD_THROTTLES

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        user = self.request.user
        subject = get_visible_subject(user, self.kwargs["slug"])
        if not can_view_content(user, subject):
            raise forbidden()
        files = SubjectFile.objects.filter(subject=subject).select_related("subject", "lecture", "recipient")
        if user.role == Role.STUDENT:
            files = files.filter(~Q(kind=FileKind.CERTIFICATE) | Q(recipient=user))
        return files

    def create(self, request, slug):
        subject = get_managed_subject(request.user, slug)
        reject_oversized_body(request, settings.MAX_SUBJECT_FILE_SIZE)
        serializer = FileUploadSerializer(data=request.data, context={"subject": subject})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        meta = validate_upload(data["file"], SUBJECT_EXTENSIONS, settings.MAX_SUBJECT_FILE_SIZE)
        extension = meta["original_name"].rsplit(".", 1)[-1].lower()
        item = SubjectFile.objects.create(
            subject=subject, uploaded_by=request.user, file_type=FILE_TYPES[extension], **meta, **data
        )
        return Response(self.get_serializer(item).data, status=201)


@extend_schema(tags=["me"])
class MyCertificatesViewSet(FileListViewSet):
    """Certificates stay available after leaving a subject or its archiving."""

    permission_classes = [IsStudent]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        return SubjectFile.objects.filter(
            kind=FileKind.CERTIFICATE, recipient=self.request.user
        ).select_related("subject", "lecture", "recipient")


@extend_schema(tags=["files"])
class SubjectFileView(APIView):
    parser_classes = [JSONParser]

    def find(self, request, pk):
        item = (
            SubjectFile.objects.filter(visible_filter(request.user, "subject__"), pk=pk)
            .select_related("subject", "lecture", "recipient")
            .first()
        )
        if item is None:
            raise Http404
        if not can_manage(request.user, item.subject):
            raise forbidden()
        return item

    @extend_schema(request=FileEditSerializer(partial=True), responses=SubjectFileSerializer)
    def patch(self, request, pk):
        item = self.find(request, pk)
        serializer = FileEditSerializer(
            item, data=request.data, partial=True, context={"subject": item.subject}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(SubjectFileSerializer(self.find(request, pk)).data)

    @extend_schema(responses={204: None})
    @transaction.atomic
    def delete(self, request, pk):
        item = self.find(request, pk)
        record(request.user, "file.deleted", item, title=item.title, subject_id=str(item.subject_id))
        delete_after_commit(item.file)
        item.delete()
        return Response(status=204)


class SubjectFileDownloadView(APIView):
    @extend_schema(responses=DownloadSerializer, tags=["files"])
    def get(self, request, pk):
        user = request.user
        item = SubjectFile.objects.filter(pk=pk).select_related("subject").first()
        if item is None:
            raise Http404
        if item.kind == FileKind.CERTIFICATE:
            if item.recipient_id != user.pk and not can_manage(user, item.subject):
                raise Http404
        elif not can_view_content(user, item.subject):
            raise Http404
        return Response(download_link(item.file, item.original_name, request))


class SignedDownloadView(APIView):
    """Serves local files for links created by download_link()."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(exclude=True)
    def get(self, request):
        try:
            data = signing.loads(
                request.query_params.get("token", ""), salt=DOWNLOAD_SALT, max_age=settings.DOWNLOAD_LINK_SECONDS
            )
        except signing.BadSignature as exc:
            raise ApiError("link_expired", "This download link is no longer valid.", 403) from exc
        try:
            content = storages["default"].open(data["path"])
        except FileNotFoundError as exc:
            raise Http404 from exc
        response = FileResponse(content, as_attachment=True, filename=data["name"])
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
