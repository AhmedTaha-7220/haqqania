from common.filters import CsvFilter, DateFromFilter, DateToFilter, FilterSet, SlugOrIdFilter, one_of, uuid_value

from .models import Enrollment, EnrollmentSource, EnrollmentStatus


class EnrollmentFilter(FilterSet):
    status = CsvFilter(field_name="status", parse=one_of(EnrollmentStatus))
    subject = SlugOrIdFilter(field_name="subject")
    student = CsvFilter(field_name="student", parse=uuid_value)
    source = CsvFilter(field_name="source", parse=one_of(EnrollmentSource))
    created_after = DateFromFilter("created_at")
    created_before = DateToFilter("created_at")

    class Meta:
        model = Enrollment
        fields = []


class StudentFilter(FilterSet):
    status = CsvFilter(field_name="status", parse=one_of(EnrollmentStatus))
    joined_after = DateFromFilter("activated_at")
    joined_before = DateToFilter("activated_at")

    admin_only = ("status",)

    class Meta:
        model = Enrollment
        fields = []
