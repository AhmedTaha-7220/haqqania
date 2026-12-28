from rest_framework import serializers

from accounts.serializers import SubjectRefSerializer
from files.serializers import LectureRefSerializer, RecipientSerializer
from subjects.models import Lecture

from .models import Audience, EmailMessage, EmailRecipient


class SendMessageSerializer(serializers.Serializer):
    audience = serializers.ChoiceField(choices=Audience.choices)
    recipient_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=5000)
    title = serializers.CharField(max_length=200)
    body = serializers.CharField(max_length=10_000)
    lecture_id = serializers.UUIDField(required=False, allow_null=True)

    def validate_title(self, value):
        return " ".join(value.split())

    def validate(self, data):
        lecture_id = data.pop("lecture_id", None)
        if lecture_id:
            data["lecture"] = Lecture.objects.filter(pk=lecture_id, subject=self.context["subject"]).first()
            if data["lecture"] is None:
                raise serializers.ValidationError({"lecture_id": ["The lecture must belong to this subject."]})
        return data


class SentSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    recipients_count = serializers.IntegerField(read_only=True)


class EmailMessageSerializer(serializers.ModelSerializer):
    subject = SubjectRefSerializer(read_only=True)
    lecture = LectureRefSerializer(read_only=True, allow_null=True)
    sender = RecipientSerializer(read_only=True, allow_null=True)
    recipients_count = serializers.IntegerField(read_only=True)
    sent_count = serializers.IntegerField(read_only=True)
    failed_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = EmailMessage
        fields = [
            "id", "subject", "lecture", "sender", "audience", "title", "recipients_count", "sent_count",
            "failed_count", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class RecipientStatusSerializer(serializers.ModelSerializer):
    student = RecipientSerializer(read_only=True, allow_null=True)

    class Meta:
        model = EmailRecipient
        fields = ["student", "email", "status", "error", "sent_at"]
        read_only_fields = fields


class MessageDetailSerializer(EmailMessageSerializer):
    recipients = RecipientStatusSerializer(many=True, read_only=True)

    class Meta(EmailMessageSerializer.Meta):
        fields = [*EmailMessageSerializer.Meta.fields, "body", "recipients"]
        read_only_fields = fields
