from common.filters import CsvFilter, DateFromFilter, DateToFilter, FilterSet, one_of, uuid_value

from .models import FileKind, FileType, SubjectFile


class SubjectFileFilter(FilterSet):
    file_type = CsvFilter(field_name="file_type", parse=one_of(FileType))
    kind = CsvFilter(field_name="kind", parse=one_of(FileKind))
    lecture = CsvFilter(field_name="lecture", parse=uuid_value, allow_none=True)
    uploaded_after = DateFromFilter("created_at")
    uploaded_before = DateToFilter("created_at")

    class Meta:
        model = SubjectFile
        fields = []
