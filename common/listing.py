"""Search, filters, ordering, grouping and pagination shared by every list."""

import zoneinfo
from dataclasses import dataclass
from typing import Any, Callable

from django.db.models import Count, F, Q, Window
from django.db.models.functions import RowNumber, TruncMonth
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema_view, extend_schema
from rest_framework import mixins
from rest_framework.exceptions import ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from .filters import is_admin
from .pagination import Pagination


@dataclass
class Group:
    """One allowed group_by value.

    key:   expression to group on.
    label: field path or {key: label} mapping used for display; defaults to the key.
    """

    key: Any
    label: Any = None
    admin_only: bool = False
    format: Callable = staticmethod(lambda value: value)


def choice_group(field, choices, **kwargs):
    return Group(key=field, label=dict(choices.choices), **kwargs)


def bool_group(field, yes, no):
    return Group(key=field, label={True: yes, False: no}, format=lambda v: str(v).lower())


def month_group(field):
    return Group(key=lambda tz: TruncMonth(field, tzinfo=tz), format=lambda v: v.strftime("%Y-%m"))


def viewer_timezone(request):
    if request.user.is_authenticated:
        return request.user.profile.tz
    return zoneinfo.ZoneInfo("UTC")


LIST_PARAMETERS = [
    OpenApiParameter("ordering", str, description="Comma-separated fields; prefix with - to reverse."),
    OpenApiParameter("group_by", str, description="Return groups instead of a flat list."),
    OpenApiParameter("group_size", int, description="Items per group (default 5, max 20)."),
]


class ListingMixin(mixins.ListModelMixin):
    pagination_class = Pagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    ordering_fields: dict = {}  # public name -> model path
    default_ordering = ("-created_at",)
    groups: dict = {}  # public name -> Group

    def get_ordering(self):
        raw = self.request.query_params.get("ordering")
        if not raw:
            order = [name for name in self.default_ordering]
        else:
            order = []
            for name in filter(None, (part.strip() for part in raw.split(","))):
                field = self.ordering_fields.get(name.lstrip("-"))
                if field is None or name.startswith("--"):
                    raise ValidationError({"ordering": [f'Cannot order by "{name}".']})
                order.append(f"-{field}" if name.startswith("-") else field)
        expressions = [
            F(name[1:]).desc(nulls_last=True) if name.startswith("-") else F(name).asc(nulls_last=True)
            for name in order
        ]
        return [*expressions, F("id").asc()]

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        ordering = self.get_ordering()
        if request.query_params.get("group_by"):
            return self.grouped(queryset, ordering)
        page = self.paginate_queryset(queryset.order_by(*ordering))
        return self.get_paginated_response(self.serialize(page))

    def serialize(self, items):
        return self.get_serializer(items, many=True).data

    def grouped(self, queryset, ordering):
        name = self.request.query_params["group_by"]
        group = self.groups.get(name)
        if group is None or (group.admin_only and not is_admin(self.request)):
            raise ValidationError({"group_by": [f'Cannot group by "{name}".']})
        try:
            size = int(self.request.query_params.get("group_size") or 5)
            if size < 1:
                raise ValueError
        except ValueError as exc:
            raise ValidationError({"group_size": ["Enter a positive whole number."]}) from exc
        size = min(size, 20)

        key = group.key(viewer_timezone(self.request)) if callable(group.key) else F(group.key)
        queryset = queryset.annotate(_group=key)
        columns = ["_group"]
        if isinstance(group.label, str):
            queryset = queryset.annotate(_label=F(group.label))
            columns.append("_label")
        totals = (
            queryset.order_by()
            .values(*columns)
            .annotate(_total=Count("pk"))
            .order_by(F("_group").asc(nulls_last=True))
        )
        page = self.paginate_queryset(totals)

        # One query fetches the first items of every group on this page.
        keys = [row["_group"] for row in page]
        wanted = Q(_group__in=[k for k in keys if k is not None])
        if None in keys:
            wanted |= Q(_group__isnull=True)
        items = (
            queryset.filter(wanted)
            .annotate(_row=Window(RowNumber(), partition_by=[F("_group")], order_by=ordering))
            .filter(_row__lte=size)
            .order_by("_row")
        )
        buckets = {}
        for item in items:
            buckets.setdefault(item._group, []).append(item)

        groups = []
        for row in page:
            value = row["_group"]
            if value is None:
                shown, label = None, None
            else:
                shown = group.format(value)
                if isinstance(group.label, str):
                    label = row["_label"]
                else:
                    label = str((group.label or {}).get(value, shown))
            groups.append(
                {
                    "key": shown,
                    "label": label,
                    "count": row["_total"],
                    "results": self.serialize(buckets.get(value, [])),
                }
            )
        return Response({"group_by": name, **self.paginator.meta(), "groups": groups})


@extend_schema_view(list=extend_schema(parameters=LIST_PARAMETERS))
class ListViewSet(ListingMixin, GenericViewSet):
    """Base for read-only list endpoints."""
