import zoneinfo

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from common.files import public_url

from .models import Profile, ProfileFile, Role, User, normalize_email

PUBLIC_ROLES = [choice for choice in Role.choices if choice[0] != Role.ADMIN]


def check_password_strength(password, user=None):
    try:
        validate_password(password, user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.messages) from exc
    return password


class EmailField(serializers.EmailField):
    def to_internal_value(self, data):
        return normalize_email(super().to_internal_value(data))


class PasswordField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(write_only=True, trim_whitespace=False, max_length=128, **kwargs)


class CodeField(serializers.RegexField):
    def __init__(self, **kwargs):
        super().__init__(r"^\d{6}$", **kwargs)
        self.error_messages["invalid"] = "Enter the 6-digit code."


# --- Requests ------------------------------------------------------------------


class RegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = EmailField(max_length=254)
    password = PasswordField()
    role = serializers.ChoiceField(choices=PUBLIC_ROLES)

    def validate(self, data):
        candidate = User(email=data["email"], full_name=data["full_name"])
        try:
            check_password_strength(data["password"], candidate)
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"password": exc.detail}) from exc
        return data


class EmailSerializer(serializers.Serializer):
    email = EmailField()


class EmailCodeSerializer(EmailSerializer):
    code = CodeField()


class LoginSerializer(EmailSerializer):
    password = PasswordField()


class NewPasswordSerializer(serializers.Serializer):
    new_password = PasswordField()

    def validate_new_password(self, value):
        return check_password_strength(value, self.context.get("user"))


class ResetPasswordSerializer(NewPasswordSerializer):
    reset_token = serializers.CharField()


class AcceptInvitationSerializer(NewPasswordSerializer):
    uid = serializers.UUIDField()
    token = serializers.CharField()


class CurrentPasswordMixin(serializers.Serializer):
    current_password = PasswordField()

    def validate_current_password(self, value):
        if not self.context["user"].check_password(value):
            raise serializers.ValidationError("The current password is not correct.")
        return value


class ChangePasswordSerializer(CurrentPasswordMixin, NewPasswordSerializer):
    pass


class ChangeEmailSerializer(CurrentPasswordMixin):
    new_email = EmailField()


class CodeSerializer(serializers.Serializer):
    code = CodeField()


class InviteSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = EmailField(max_length=254)
    role = serializers.ChoiceField(choices=Role.choices)

    def validate_email(self, value):
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value


class ApproveSerializer(serializers.Serializer):
    subject_id = serializers.UUIDField(required=False, allow_null=True)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)


# --- Responses --------------------------------------------------------------------


class MessageSerializer(serializers.Serializer):
    message = serializers.CharField(read_only=True)


class PersonSerializer(serializers.ModelSerializer):
    """The smallest safe view of a user."""

    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "full_name", "avatar_url"]
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.URI)
    def get_avatar_url(self, user) -> str | None:
        return public_url(user.profile.avatar, self.context.get("request"))


class PublicTeacherSerializer(PersonSerializer):
    bio = serializers.CharField(source="profile.bio", read_only=True)

    class Meta(PersonSerializer.Meta):
        fields = ["id", "full_name", "avatar_url", "bio"]
        read_only_fields = fields


class SessionUserSerializer(PersonSerializer):
    class Meta(PersonSerializer.Meta):
        fields = ["id", "full_name", "email", "role", "status", "avatar_url"]
        read_only_fields = fields


class SessionSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)
    user = SessionUserSerializer(read_only=True)


class ProfileFileSerializer(serializers.ModelSerializer):
    file = serializers.FileField(write_only=True)

    class Meta:
        model = ProfileFile
        fields = ["id", "kind", "title", "file", "original_name", "mime_type", "size_bytes", "created_at"]
        read_only_fields = ["original_name", "mime_type", "size_bytes"]

    def update(self, instance, validated_data):
        validated_data.pop("file", None)  # A stored file is never replaced.
        return super().update(instance, validated_data)


class SubjectRefSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    title = serializers.CharField(read_only=True)
    slug = serializers.CharField(read_only=True)


class ProfileSerializer(serializers.ModelSerializer):
    age = serializers.IntegerField(read_only=True, allow_null=True)
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = Profile
        fields = [
            "date_of_birth", "age", "bio", "avatar_url", "phone", "country", "city", "timezone",
            "education_level", "specialization", "years_of_experience", "linkedin_url",
        ]  # fmt: skip

    @extend_schema_field(OpenApiTypes.URI)
    def get_avatar_url(self, profile) -> str | None:
        return public_url(profile.avatar, self.context.get("request"))

    def validate_date_of_birth(self, value):
        if value and value >= timezone.localdate():
            raise serializers.ValidationError("The date of birth must be in the past.")
        return value

    def validate_timezone(self, value):
        if value not in zoneinfo.available_timezones():
            raise serializers.ValidationError("Unknown timezone.")
        return value

    def validate(self, data):
        # Store "no value" one way, so filters and groups see it as missing.
        for name in ("phone", "country", "city", "education_level", "specialization", "linkedin_url"):
            if data.get(name) == "":
                data[name] = None
        return data


class UserDetailSerializer(serializers.ModelSerializer):
    """Full profile, used by /me/ and by those allowed to view another user."""

    profile = ProfileSerializer()
    subjects = serializers.SerializerMethodField()
    files = ProfileFileSerializer(source="profile_files", many=True, read_only=True)

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "role", "status", "profile", "subjects", "files", "created_at"]
        read_only_fields = ["id", "email", "role", "status", "created_at"]

    @extend_schema_field(SubjectRefSerializer(many=True))
    def get_subjects(self, user):
        from subjects.selectors import subjects_of

        return SubjectRefSerializer(subjects_of(user), many=True).data

    def update(self, user, data):
        profile_data = data.pop("profile", None)
        if "full_name" in data:
            user.full_name = data["full_name"]
            user.save(update_fields=["full_name", "updated_at"])
        if profile_data:
            for name, value in profile_data.items():
                setattr(user.profile, name, value)
            user.profile.save()
        return user


class AdminUserDetailSerializer(UserDetailSerializer):
    class Meta(UserDetailSerializer.Meta):
        fields = [*UserDetailSerializer.Meta.fields, "status_reason", "email_verified_at", "approved_at", "last_login"]
        read_only_fields = [
            *UserDetailSerializer.Meta.read_only_fields,
            "status_reason", "email_verified_at", "approved_at", "last_login",
        ]  # fmt: skip


class UserListSerializer(PersonSerializer):
    phone = serializers.CharField(source="profile.phone", read_only=True, allow_null=True)
    country = serializers.CharField(source="profile.country", read_only=True, allow_null=True)
    specialization = serializers.CharField(source="profile.specialization", read_only=True, allow_null=True)
    subjects = serializers.SerializerMethodField()

    class Meta(PersonSerializer.Meta):
        fields = [
            "id", "full_name", "email", "role", "status", "status_reason", "avatar_url", "phone",
            "country", "specialization", "subjects", "created_at",
        ]  # fmt: skip
        read_only_fields = fields

    @extend_schema_field(SubjectRefSerializer(many=True))
    def get_subjects(self, user):
        if user.role == Role.TEACHER:
            subject = getattr(user, "subject", None)
            subjects = [subject] if subject else []
        else:
            subjects = [enrollment.subject for enrollment in user.active_enrollments]
        return SubjectRefSerializer(subjects, many=True).data


class AvatarSerializer(serializers.Serializer):
    avatar = serializers.ImageField(write_only=True)


class DownloadSerializer(serializers.Serializer):
    url = serializers.URLField(read_only=True)
    expires_in = serializers.IntegerField(read_only=True)
