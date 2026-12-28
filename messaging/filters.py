from common.filters import CsvFilter, DateFromFilter, DateToFilter, FilterSet, SlugOrIdFilter, one_of, uuid_value

from .models import Audience, EmailMessage


class MessageFilter(FilterSet):
    subject = SlugOrIdFilter(field_name="subject")
    audience = CsvFilter(field_name="audience", parse=one_of(Audience))
    lecture = CsvFilter(field_name="lecture", parse=uuid_value, allow_none=True)
    sent_after = DateFromFilter("created_at")
    sent_before = DateToFilter("created_at")

    class Meta:
        model = EmailMessage
        fields = []
