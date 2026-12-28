import uuid

from django.db.models import Count, IntegerField, OuterRef, Prefetch, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role
from common.exceptions import ApiError
from common.listing import Group, ListViewSet, month_group
from common.permissions import IsTeacherOrAdmin
from subjects.selectors import get_managed_subject

from .filters import MessageFilter
from .models import EmailMessage, EmailRecipient, RecipientStatus
from .serializers import EmailMessageSerializer, MessageDetailSerializer, SendMessageSerializer, SentSerializer
from .services import send_message


@extend_schema(tags=["messages"])
class SendMessageView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("Idempotency-Key", uuid.UUID, OpenApiParameter.HEADER, required=True)],
        request=SendMessageSerializer,
        responses={202: SentSerializer},
    )
    def post(self, request, slug):
        subject = get_managed_subject(request.user, slug)
        try:
            key = uuid.UUID(request.headers.get("Idempotency-Key", ""))
        except ValueError as exc:
            raise ApiError("validation_error", "Send an Idempotency-Key header containing a UUID.") from exc
        serializer = SendMessageSerializer(data=request.data, context={"subject": subject})
        serializer.is_valid(raise_exception=True)
        message = send_message(request.user, subject, key, **serializer.validated_data)
        return Response({"id": message.pk, "recipients_count": message.recipients.count()}, status=202)


def recipient_count(**filters):
    counted = (
        EmailRecipient.objects.filter(message=OuterRef("pk"), **filters)
        .order_by()
        .values("message")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return Coalesce(Subquery(counted, output_field=IntegerField()), 0)


@extend_schema(tags=["messages"])
class MessageViewSet(ListViewSet):
    permission_classes = [IsTeacherOrAdmin]
    serializer_class = EmailMessageSerializer
    filterset_class = MessageFilter
    search_fields = ["title"]
    ordering_fields = {"created_at": "created_at"}
    groups = {
        "subject": Group("subject__slug", label="subject__title"),
        "month": month_group("created_at"),
    }
    queryset = EmailMessage.objects.none()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset
        messages = EmailMessage.objects.select_related("subject", "lecture", "sender").annotate(
            recipients_count=recipient_count(),
            sent_count=recipient_count(status=RecipientStatus.SENT),
            failed_count=recipient_count(status=RecipientStatus.FAILED),
        )
        if self.request.user.role != Role.ADMIN:
            messages = messages.filter(sender=self.request.user)
        return messages

    @extend_schema(responses=MessageDetailSerializer)
    def retrieve(self, request, pk):
        recipients = EmailRecipient.objects.select_related("student").order_by("student__full_name", "id")
        messages = self.get_queryset().prefetch_related(Prefetch("recipients", queryset=recipients))
        return Response(MessageDetailSerializer(get_object_or_404(messages, pk=pk)).data)
