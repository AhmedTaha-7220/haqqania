from datetime import date

import django_filters
from django.db.models import Q
from django.utils import timezone

from common.filters import CsvFilter, DateFromFilter, DateToFilter, FilterSet, one_of, uuid_value
from enrollments.models import EnrollmentStatus

from .models import Role, User, UserStatus


def years_ago(years):
    today = timezone.localdate()
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # 29 February
        return date(today.year - years, 3, 1)


class UserFilter(FilterSet):
    role = CsvFilter(field_name="role", parse=one_of(Role))
    status = CsvFilter(field_name="status", parse=one_of(UserStatus))
    subject = CsvFilter(parse=uuid_value, method="by_subject")
    country = CsvFilter(field_name="profile__country", allow_none=True)
    age_min = django_filters.NumberFilter(method="by_age_min", min_value=0, max_value=150)
    age_max = django_filters.NumberFilter(method="by_age_max", min_value=0, max_value=150)
    joined_after = DateFromFilter("created_at")
    joined_before = DateToFilter("created_at")

    class Meta:
        model = User
        fields = []

    def by_subject(self, qs, name, value):
        if not value:
            return qs
        students = Q(enrollments__subject__in=value, enrollments__status=EnrollmentStatus.ACTIVE)
        ids = User.objects.filter(students | Q(subject__in=value)).values("pk")
        return qs.filter(pk__in=ids)

    def by_age_min(self, qs, name, value):
        return qs.filter(profile__date_of_birth__lte=years_ago(int(value)))

    def by_age_max(self, qs, name, value):
        return qs.filter(profile__date_of_birth__gt=years_ago(int(value) + 1))


