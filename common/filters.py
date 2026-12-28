"""Strict filters: a bad value is a 400, never silently ignored."""

import uuid

import django_filters
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

NONE = "none"  # Selects rows without a value, e.g. ?category=none


def one_of(choices):
    valid = set(choices.values)

    def parse(value):
        if value not in valid:
            raise ValidationError(f'"{value}" is not a valid choice.')
        return value

    return parse


def uuid_value(value):
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ValidationError(f'"{value}" is not a valid ID.') from exc


class _CsvField(forms.CharField):
    def __init__(self, *args, parse=str, allow_none=False, **kwargs):
        self.parse, self.allow_none = parse, allow_none
        super().__init__(*args, **kwargs)

    def clean(self, value):
        values = []
        for part in filter(None, (p.strip() for p in super().clean(value).split(","))):
            values.append(None if self.allow_none and part == NONE else self.parse(part))
        return values


class CsvFilter(django_filters.Filter):
    """?level=beginner,advanced matches either value."""

    field_class = _CsvField

    def filter(self, qs, value):
        if not value:
            return qs
        query = Q(**{f"{self.field_name}__in": [v for v in value if v is not None]})
        if None in value:
            query |= Q(**{f"{self.field_name}__isnull": True})
        return qs.filter(query)


class SlugOrIdFilter(CsvFilter):
    """Accepts slugs or IDs of a related object."""

    def filter(self, qs, value):
        if not value:
            return qs
        query = Q()
        for item in value:
            if item is None:
                query |= Q(**{f"{self.field_name}__isnull": True})
                continue
            try:
                query |= Q(**{f"{self.field_name}__id": uuid.UUID(item)})
            except ValueError:
                query |= Q(**{f"{self.field_name}__slug": item})
        return qs.filter(query)


class _BoolField(forms.CharField):
    def clean(self, value):
        value = super().clean(value).lower()
        if value == "":
            return None
        if value not in ("true", "false"):
            raise ValidationError('Use "true" or "false".')
        return value == "true"


class BoolFilter(django_filters.Filter):
    field_class = _BoolField

    def filter(self, qs, value):
        return qs if value is None else super().filter(qs, value)


class DateFromFilter(django_filters.DateFilter):
    def __init__(self, field_name, **kwargs):
        super().__init__(field_name=field_name, **kwargs)
        self.lookup_expr = "date__gte"


class DateToFilter(django_filters.DateFilter):
    def __init__(self, field_name, **kwargs):
        super().__init__(field_name=field_name, **kwargs)
        self.lookup_expr = "date__lte"


class FilterSet(django_filters.FilterSet):
    """Names listed in admin_only are ignored for everyone else."""

    admin_only = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not is_admin(self.request):
            for name in self.admin_only:
                self.filters.pop(name, None)


def is_admin(request):
    return bool(request and request.user.is_authenticated and request.user.role == "admin")
