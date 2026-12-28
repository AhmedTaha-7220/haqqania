from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from rest_framework import exceptions, status


class ApiError(exceptions.APIException):
    """An error with a stable code the frontend can rely on."""

    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(self, code, message, status_code=None, fields=None):
        super().__init__(detail=message, code=code)
        self.code = code
        self.fields = fields or {}
        if status_code:
            self.status_code = status_code


def conflict(code, message):
    return ApiError(code, message, status.HTTP_409_CONFLICT)


def body(code, message, fields=None):
    return {"error": {"code": code, "message": str(message), "fields": fields or {}}}


def _flatten(detail, prefix=""):
    """Turn DRF's nested errors into {"field.path": ["message"]}."""
    fields = {}
    if isinstance(detail, dict):
        for key, value in detail.items():
            fields.update(_flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(detail, list) and any(isinstance(item, (dict, list)) for item in detail):
        for index, item in enumerate(detail):
            if item:
                fields.update(_flatten(item, f"{prefix}.{index}" if prefix else str(index)))
    else:
        items = detail if isinstance(detail, list) else [detail]
        fields[prefix or "non_field_errors"] = [str(item) for item in items]
    return fields


def exception_handler(exc, context):
    # Imported here because rest_framework.views loads our authentication class.
    from rest_framework.views import exception_handler as drf_exception_handler

    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)  # Sets Retry-After and WWW-Authenticate.
    if response is None:
        return None

    if isinstance(exc, ApiError):
        response.data = body(exc.code, exc.detail, exc.fields)
    elif isinstance(exc, exceptions.ValidationError):
        fields = _flatten(exc.detail)
        general = fields.pop("non_field_errors", None)
        message = general[0] if general else "Please correct the highlighted fields."
        response.data = body("validation_error", message, fields)
    elif isinstance(exc, exceptions.Throttled):
        response.data = body("throttled", "Too many requests. Please try again later.")
    elif isinstance(exc, (exceptions.NotAuthenticated, exceptions.AuthenticationFailed)):
        response.data = body("not_authenticated", "Please sign in to continue.")
    elif isinstance(exc, exceptions.PermissionDenied):
        response.data = body("permission_denied", "You are not allowed to do this.")
    elif isinstance(exc, exceptions.NotFound):
        response.data = body("not_found", "Not found.")
    else:
        response.data = body(getattr(exc, "default_code", "error"), exc.detail)
    return response


def json_404(request, exception=None):
    return JsonResponse(body("not_found", "Not found."), status=404)


def json_500(request):
    return JsonResponse(body("server_error", "Something went wrong on our side."), status=500)
