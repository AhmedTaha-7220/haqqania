from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers

from accounts.serializers import PublicTeacherSerializer, SubjectRefSerializer
from common.files import public_url
from enrollments.models import EnrollmentStatus

from .models import Category, Lecture, LectureStatus, Subject, SubjectStatus, TimeState
from .selectors import can_manage, can_view_content, enrollment_status, time_state
from .services import missing_for_publish


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "slug"]
        read_only_fields = ["slug"]


class SubjectListSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    teacher = PublicTeacherSerializer(read_only=True, allow_null=True)
    cover_url = serializers.SerializerMethodField()
    students_count = serializers.IntegerField(read_only=True)
    lectures_count = serializers.IntegerField(read_only=True)
    is_full = serializers.SerializerMethodField()
    viewer = serializers.SerializerMethodField()

    class Meta:
        model = Subject
        fields = [
            "id", "slug", "code", "title", "short_description", "category", "level", "language",
            "cover_url", "teacher", "is_free", "price", "currency", "capacity", "students_count",
            "is_full", "status", "start_date", "end_date", "lectures_count", "viewer",
        ]  # fmt: skip
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.URI)
    def get_cover_url(self, subject) -> str | None:
        return public_url(subject.cover_image, self.context.get("request"))

    def get_is_full(self, subject) -> bool:
        return subject.capacity is not None and subject.students_count >= subject.capacity

    @extend_schema_field(
        inline_serializer(
            "SubjectViewer",
            {
                "enrollment_status": serializers.ChoiceField(choices=EnrollmentStatus.choices, allow_null=True),
                "can_view_content": serializers.BooleanField(),
                "can_manage": serializers.BooleanField(),
            },
        )
    )
    def get_viewer(self, subject):
        user = self.context["request"].user
        return {
            "enrollment_status": enrollment_status(user, subject),
            "can_view_content": can_view_content(user, subject),
            "can_manage": can_manage(user, subject),
        }


class SubjectDetailSerializer(SubjectListSerializer):
    class Meta(SubjectListSerializer.Meta):
        fields = [*SubjectListSerializer.Meta.fields, "description", "learning_outcomes", "requirements"]
        read_only_fields = fields


class MySubjectSerializer(SubjectListSerializer):
    files_count = serializers.IntegerField(read_only=True)
    upcoming_lectures_count = serializers.IntegerField(read_only=True)

    class Meta(SubjectListSerializer.Meta):
        fields = [*SubjectListSerializer.Meta.fields, "files_count", "upcoming_lectures_count"]
        read_only_fields = fields


class SubjectWriteSerializer(serializers.ModelSerializer):
    category_id = serializers.PrimaryKeyRelatedField(
        source="category", queryset=Category.objects.all(), required=False, allow_null=True
    )
    learning_outcomes = serializers.ListField(
        child=serializers.CharField(max_length=300), required=False, max_length=30
    )
    requirements = serializers.ListField(
        child=serializers.CharField(max_length=300), required=False, max_length=30
    )
    currency = serializers.RegexField(r"^[A-Za-z]{3}$", required=False)

    class Meta:
        model = Subject
        fields = [
            "title", "code", "short_description", "description", "learning_outcomes", "requirements",
            "category_id", "level", "language", "is_free", "price", "currency", "capacity",
            "start_date", "end_date",
        ]  # fmt: skip

    def validate_currency(self, value):
        return value.upper()

    def validate(self, data):
        def current(name, default=None):
            return data.get(name, getattr(self.instance, name, default))

        if current("is_free", False):
            if data.get("price"):
                raise serializers.ValidationError({"price": ["A free subject cannot have a price."]})
            data["price"] = 0
        elif not current("price") or current("price") <= 0:
            raise serializers.ValidationError({"price": ["Enter a price above zero, or mark it as free."]})

        start, end = current("start_date"), current("end_date")
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": ["The end date cannot be before the start date."]})

        if self.instance and self.instance.status == SubjectStatus.PUBLISHED:
            preview = Subject(
                **{
                    name: current(name)
                    for name in ("title", "short_description", "description", "learning_outcomes")
                }
            )
            missing = missing_for_publish(preview)
            if missing:
                raise serializers.ValidationError(missing)
        return data


class CoverSerializer(serializers.Serializer):
    cover = serializers.ImageField(write_only=True)


class AssignTeacherSerializer(serializers.Serializer):
    teacher_id = serializers.UUIDField()


class LectureSerializer(serializers.ModelSerializer):
    subject = SubjectRefSerializer(read_only=True)
    time_state = serializers.SerializerMethodField()

    class Meta:
        model = Lecture
        fields = [
            "id", "subject", "title", "description", "lecturer_name", "starts_at", "duration_minutes",
            "meeting_url", "status", "time_state", "created_at",
        ]  # fmt: skip
        read_only_fields = ["status"]
        extra_kwargs = {"lecturer_name": {"required": False, "allow_blank": True}}

    @extend_schema_field(serializers.ChoiceField(choices=TimeState.choices))
    def get_time_state(self, lecture):
        return time_state(lecture)

    def to_representation(self, lecture):
        data = super().to_representation(lecture)
        # Fail closed: callers must say explicitly that the viewer has access.
        if not self.context.get("content_access"):
            data["meeting_url"] = data["description"] = None
        elif lecture.status == LectureStatus.CANCELLED and not self.context.get("can_manage"):
            data["meeting_url"] = None
        return data
