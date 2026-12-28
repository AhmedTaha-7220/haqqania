import zoneinfo

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.validators import MaxLengthValidator, RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.contrib.postgres.indexes import GinIndex
from django.utils import timezone

from common.models import BaseModel
from common.storage import public_storage, random_name


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    TEACHER = "teacher", "Teacher"
    STUDENT = "student", "Student"


class UserStatus(models.TextChoices):
    PENDING_VERIFICATION = "pending_verification", "Pending verification"
    INVITED = "invited", "Invited"
    PENDING_APPROVAL = "pending_approval", "Pending approval"
    ACTIVE = "active", "Active"
    REJECTED = "rejected", "Rejected"
    SUSPENDED = "suspended", "Suspended"
    DELETED = "deleted", "Deleted"


def normalize_email(email):
    return (email or "").strip().lower()


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **fields):
        user = self.model(email=email, **fields)
        user.set_password(password)  # None makes the password unusable.
        user.save(using=self._db)
        Profile.objects.create(user=user)
        return user

    def create_superuser(self, email, password=None, **fields):
        fields.update(
            role=Role.ADMIN,
            status=UserStatus.ACTIVE,
            email_verified_at=timezone.now(),
            is_staff=True,
            is_superuser=True,
        )
        return self.create_user(email, password, **fields)

    def get_by_natural_key(self, email):
        return self.get(email=normalize_email(email))


class User(BaseModel, AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(max_length=254, unique=True)
    full_name = models.CharField(max_length=150)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.STUDENT)
    status = models.CharField(
        max_length=24, choices=UserStatus.choices, default=UserStatus.PENDING_VERIFICATION
    )
    status_reason = models.TextField(null=True, blank=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    is_staff = models.BooleanField(default=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]
    objects = UserManager()

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="user_email_unique_ci")]
        indexes = [
            models.Index(fields=["role", "status"]),
            GinIndex(fields=["full_name"], name="user_name_trgm", opclasses=["gin_trgm_ops"]),
            GinIndex(fields=["email"], name="user_email_trgm", opclasses=["gin_trgm_ops"]),
        ]

    def __str__(self):
        return self.email

    @property
    def is_active(self):
        return self.status == UserStatus.ACTIVE

    def save(self, *args, **kwargs):
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)


phone_validator = RegexValidator(
    r"^\+[1-9]\d{6,14}$", "Enter the number in international format, e.g. +201234567890."
)


def avatar_path(instance, filename):
    return random_name("avatars", filename)


def profile_file_path(instance, filename):
    return random_name(f"profiles/{instance.user_id}", filename)


class Profile(BaseModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    date_of_birth = models.DateField(null=True, blank=True)
    bio = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    avatar = models.ImageField(null=True, blank=True, storage=public_storage, upload_to=avatar_path)
    phone = models.CharField(max_length=20, null=True, blank=True, validators=[phone_validator])
    country = models.CharField(max_length=100, null=True, blank=True)
    city = models.CharField(max_length=100, null=True, blank=True)
    timezone = models.CharField(max_length=64, default="UTC")
    education_level = models.CharField(max_length=100, null=True, blank=True)
    specialization = models.CharField(max_length=150, null=True, blank=True)
    years_of_experience = models.PositiveSmallIntegerField(null=True, blank=True)
    linkedin_url = models.URLField(null=True, blank=True)

    @property
    def age(self):
        born = self.date_of_birth
        if not born:
            return None
        today = timezone.localdate()
        return today.year - born.year - ((today.month, today.day) < (born.month, born.day))

    @property
    def tz(self):
        try:
            return zoneinfo.ZoneInfo(self.timezone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            return zoneinfo.ZoneInfo("UTC")


class ProfileFileKind(models.TextChoices):
    CV = "cv", "CV"
    CERTIFICATE = "certificate", "Certificate"
    OTHER = "other", "Other"


class ProfileFile(BaseModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="profile_files")
    kind = models.CharField(max_length=12, choices=ProfileFileKind.choices)
    title = models.CharField(max_length=200)
    file = models.FileField(upload_to=profile_file_path, max_length=255)
    original_name = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()

    class Meta:
        ordering = ["-created_at", "id"]


class OtpPurpose(models.TextChoices):
    VERIFY_EMAIL = "verify_email", "Verify email"
    RESET_PASSWORD = "reset_password", "Reset password"
    CHANGE_EMAIL = "change_email", "Change email"


class OtpCode(BaseModel):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="otp_codes")
    purpose = models.CharField(max_length=20, choices=OtpPurpose.choices)
    code_hash = models.CharField(max_length=128)
    new_email = models.EmailField(null=True, blank=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "purpose", "-created_at"])]
