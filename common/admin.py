"""The Django admin is a read-only window on the data.

Changes go through the API, which applies the business rules and the audit log.
"""

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.models import Group
from rest_framework.exceptions import Throttled

from accounts.models import User, normalize_email
from audit.models import AuditLog
from enrollments.models import Enrollment
from messaging.models import EmailMessage
from subjects.models import Category, Lecture, Subject

from .throttling import LoginGuard


class GuardedLoginForm(AdminAuthenticationForm):
    """Applies the same failed sign-in limits as the API."""

    def clean(self):
        guard = LoginGuard(self.request, normalize_email(self.cleaned_data.get("username")))
        try:
            guard.check()
        except Throttled:
            self.add_error(None, "Too many attempts. Please try again later.")
            return self.cleaned_data
        try:
            return super().clean()
        except Exception:
            guard.failed()
            raise


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def show(model, columns, filters=(), search=(), hide=()):
    options = {
        "list_display": columns,
        "list_filter": filters,
        "search_fields": search,
        "exclude": hide,
        "list_select_related": True,
    }
    admin.site.register(model, type(f"{model.__name__}Admin", (ReadOnlyAdmin,), options))


admin.site.unregister(Group)
admin.site.login_form = GuardedLoginForm
admin.site.site_header = admin.site.site_title = "Courses Platform"
show(User, ("email", "full_name", "role", "status"), ("role", "status"), ("email", "full_name"), ("password",))
show(Category, ("name", "slug"))
show(Subject, ("title", "code", "teacher", "status"), ("status", "is_free"), ("title", "code"))
show(Lecture, ("title", "subject", "starts_at", "status"), ("status",), ("title",))
show(Enrollment, ("student", "subject", "status", "source"), ("status", "source"))
show(EmailMessage, ("title", "subject", "sender", "created_at"), ("audience",))
show(AuditLog, ("action", "actor", "target_type", "created_at"), ("action",))
