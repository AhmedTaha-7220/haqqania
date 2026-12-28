from rest_framework import serializers

from accounts.serializers import PersonSerializer, SubjectRefSerializer

from .models import Enrollment


class StudentSerializer(PersonSerializer):
    class Meta(PersonSerializer.Meta):
        fields = ["id", "full_name", "email", "avatar_url"]
        read_only_fields = fields


class SubjectStudentSerializer(serializers.ModelSerializer):
    student = StudentSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = ["id", "student", "status", "activated_at", "created_at"]
        read_only_fields = fields


class EnrollmentSerializer(serializers.ModelSerializer):
    student = StudentSerializer(read_only=True)
    subject = SubjectRefSerializer(read_only=True)

    class Meta:
        model = Enrollment
        fields = [
            "id", "student", "subject", "status", "source", "note", "decided_at", "activated_at", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class MyEnrollmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Enrollment
        fields = ["id", "status", "activated_at", "created_at"]
        read_only_fields = fields


class AddStudentsSerializer(serializers.Serializer):
    student_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=100)


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True)
