from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.utils.text import slugify

from common.storage import public_storage, random_name
from common.models import BaseModel


def unique_slug(model, text, fallback):
    """Unicode slugs, so Arabic titles stay readable in links."""
    base = slugify(text, allow_unicode=True)[:90] or fallback
    if base == "none":  # Reserved by list filters.
        base = "none-1"
    slug, number = base, 1
    while model.objects.filter(slug=slug).exists():
        number += 1
        slug = f"{base}-{number}"
    return slug


class Category(BaseModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=110, unique=True, allow_unicode=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Category, self.name, "category")
        super().save(*args, **kwargs)


class Level(models.TextChoices):
    BEGINNER = "beginner", "Beginner"
    INTERMEDIATE = "intermediate", "Intermediate"
    ADVANCED = "advanced", "Advanced"
    ALL = "all", "All levels"


class SubjectStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PUBLISHED = "published", "Published"
    ARCHIVED = "archived", "Archived"


def cover_path(instance, filename):
    return random_name("covers", filename)


class Subject(BaseModel):
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=110, unique=True, allow_unicode=True)
    code = models.CharField(max_length=20, unique=True)
    short_description = models.CharField(max_length=300, blank=True)
    description = models.TextField(blank=True)
    learning_outcomes = models.JSONField(default=list, blank=True)
    requirements = models.JSONField(default=list, blank=True)
    category = models.ForeignKey(Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="subjects")
    level = models.CharField(max_length=12, choices=Level.choices, default=Level.ALL)
    language = models.CharField(max_length=10, default="ar")
    cover_image = models.ImageField(null=True, blank=True, storage=public_storage, upload_to=cover_path)
    # One to one: the database itself guarantees one subject per teacher and
    # one teacher per subject.
    teacher = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="subject"
    )
    is_free = models.BooleanField(default=False)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="EGP")
    capacity = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    status = models.CharField(max_length=10, choices=SubjectStatus.choices, default=SubjectStatus.DRAFT)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(is_free=True, price=0) | Q(is_free=False, price__gt=0), name="subject_price_rule"
            ),
            models.CheckConstraint(
                condition=Q(start_date=None) | Q(end_date=None) | Q(end_date__gte=F("start_date")),
                name="subject_date_order",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "category"]),
            models.Index(fields=["status", "is_free"]),
            GinIndex(fields=["title"], name="subject_title_trgm", opclasses=["gin_trgm_ops"]),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:  # Never changed afterwards, so links keep working.
            self.slug = unique_slug(Subject, self.title, "subject")
        super().save(*args, **kwargs)


# Not a URLValidator: Django REST Framework replaces those with its own, which allows http.
https_only = RegexValidator(r"^https://", "The link must start with https://")


class LectureStatus(models.TextChoices):
    SCHEDULED = "scheduled", "Scheduled"
    CANCELLED = "cancelled", "Cancelled"


class TimeState(models.TextChoices):
    UPCOMING = "upcoming", "Upcoming"
    LIVE = "live", "Live"
    PAST = "past", "Past"


class Lecture(BaseModel):
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="lectures")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    lecturer_name = models.CharField(max_length=150)
    starts_at = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(600)])
    meeting_url = models.URLField(max_length=1000, null=True, blank=True, validators=[https_only])
    status = models.CharField(max_length=10, choices=LectureStatus.choices, default=LectureStatus.SCHEDULED)

    class Meta:
        indexes = [models.Index(fields=["subject", "starts_at"])]

    def __str__(self):
        return self.title
