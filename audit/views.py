from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers

from accounts.models import User
from common.filters import CsvFilter, DateFromFilter, DateToFilter, FilterSet, uuid_value
from common.listing import ListViewSet
from common.permissions import IsAdmin

from .models import AuditLog


class AuditFilter(FilterSet):
    actor = CsvFilter(field_name="actor", parse=uuid_value)
    action = CsvFilter(field_name="action")
    target_type = CsvFilter(field_name="target_type")
    date_from = DateFromFilter("created_at")
    date_to = DateToFilter("created_at")

    class Meta:
        model = AuditLog
        fields = []


class ActorSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    full_name = serializers.CharField(read_only=True)


class AuditListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        # Names are looked up when reading, so the log itself stores no personal data.
        entries = list(data)
        ids = {str(e.target_id) for e in entries if e.target_type == "user"}
        ids |= {e.changes["student_id"] for e in entries if e.changes.get("student_id")}
        self.child.names = {str(pk): name for pk, name in User.objects.filter(pk__in=ids).values_list("pk", "full_name")}
        return super().to_representation(entries)


class AuditLogSerializer(serializers.ModelSerializer):
    actor = ActorSerializer(read_only=True, allow_null=True)
    target_label = serializers.SerializerMethodField()
    names: dict = {}

    class Meta:
        model = AuditLog
        list_serializer_class = AuditListSerializer
        fields = [
            "id", "actor", "action", "target_type", "target_id", "target_label", "changes", "ip_address", "created_at",
        ]  # fmt: skip
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.STR)
    def get_target_label(self, entry):
        person = self.names.get(str(entry.target_id)) or self.names.get(entry.changes.get("student_id"))
        return " - ".join(filter(None, [person, entry.changes.get("title")]))


@extend_schema(tags=["system"])
class AuditLogViewSet(ListViewSet):
    permission_classes = [IsAdmin]
    serializer_class = AuditLogSerializer
    filterset_class = AuditFilter
    search_fields = ["action"]
    ordering_fields = {"created_at": "created_at"}
    queryset = AuditLog.objects.select_related("actor")
