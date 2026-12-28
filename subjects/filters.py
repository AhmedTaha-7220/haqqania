import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field

from common.filters import (
    BoolFilter,
    CsvFilter,
    DateFromFilter,
    DateToFilter,
    FilterSet,
    SlugOrIdFilter,
    one_of,
    uuid_value,
)

from .models import Lecture, LectureStatus, Level, Subject, SubjectStatus, TimeState
from .selectors import time_state_filter


class SubjectFilter(FilterSet):
    category = SlugOrIdFilter(field_name="category", allow_none=True)
    level = CsvFilter(field_name="level", parse=one_of(Level))
    language = CsvFilter(field_name="language")
    is_free = BoolFilter(field_name="is_free")
    price_min = django_filters.NumberFilter(field_name="price", lookup_expr="gte")
    price_max = django_filters.NumberFilter(field_name="price", lookup_expr="lte")
    teacher = CsvFilter(field_name="teacher", parse=uuid_value)
    start_after = django_filters.DateFilter(field_name="start_date", lookup_expr="gte")
    start_before = django_filters.DateFilter(field_name="start_date", lookup_expr="lte")
    status = CsvFilter(field_name="status", parse=one_of(SubjectStatus))
    has_teacher = BoolFilter(field_name="teacher", lookup_expr="isnull", exclude=True)

    admin_only = ("status", "has_teacher")

    class Meta:
        model = Subject
        fields = []


class LectureFilter(FilterSet):
    subject = SlugOrIdFilter(field_name="subject")
    status = CsvFilter(field_name="status", parse=one_of(LectureStatus))
    time_state = CsvFilter(parse=one_of(TimeState), method="by_time_state")
    date_from = DateFromFilter("starts_at")
    date_to = DateToFilter("starts_at")

    class Meta:
        model = Lecture
        fields = []

    @extend_schema_field(OpenApiTypes.STR)
    def by_time_state(self, qs, name, value):
        return qs.filter(time_state_filter(value)) if value else qs
