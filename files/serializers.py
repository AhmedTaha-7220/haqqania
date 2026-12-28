from rest_framework import serializers

from accounts.serializers import SubjectRefSerializer
from enrollments.models import EnrollmentStatus
from subjects.models import Lecture

from .models import FileKind, SubjectFile


class LectureRefSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)


class RecipientSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    full_name = serializers.CharField(read_only=True)


class SubjectFileSerializer(serializers.ModelSerializer):
    subject = SubjectRefSerializer(read_only=True)
    lecture = LectureRefSerializer(read_only=True, allow_null=True)
    recipient = RecipientSerializer(read_only=True, allow_null=True)

    class Meta:
        model = SubjectFile
        fields = [
            "id", "subject", "lecture", "title", "description", "kind", "recipient", "file_type",
            "original_name", "mime_type", "size_bytes", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class FileEditSerializer(serializers.ModelSerializer):
    """Expects the subject in the context."""

    lecture_id = serializers.UUIDField(required=False, allow_null=True)

    class Meta:
        model = SubjectFile
        fields = ["title", "description", "kind", "lecture_id"]

    def validate_lecture_id(self, value):
        if value and not Lecture.objects.filter(pk=value, subject=self.context["subject"]).exists():
            raise serializers.ValidationError("The lecture must belong to this subject.")
        return value

    def validate_kind(self, value):
        if self.instance and value != self.instance.kind:
            if FileKind.CERTIFICATE in (value, self.instance.kind):
                raise serializers.ValidationError("A certificate cannot change kind.")
        return value


class FileUploadSerializer(FileEditSerializer):
    file = serializers.FileField()
    recipient_id = serializers.UUIDField(required=False, allow_null=True)

    class Meta(FileEditSerializer.Meta):
        fields = ["file", "title", "description", "kind", "lecture_id", "recipient_id"]

    def validate(self, data):
        recipient = data.get("recipient_id")
        if data.get("kind") == FileKind.CERTIFICATE:
            enrolled = (
                recipient
                and self.context["subject"]
                .enrollments.filter(student=recipient, status=EnrollmentStatus.ACTIVE)
                .exists()
            )
            if not enrolled:
                message = "Choose an active student of this subject."
                raise serializers.ValidationError({"recipient_id": [message]})
        elif recipient:
            raise serializers.ValidationError({"recipient_id": ["Only a certificate has a recipient."]})
        return data
