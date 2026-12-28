from django.conf import settings
from django.core.cache import cache
from django.db import connection
from drf_spectacular.utils import extend_schema, inline_serializer
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.renderers import TemplateHTMLRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import JWTAuthentication
from .permissions import IsAdmin


class HealthView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    @extend_schema(responses=inline_serializer("Health", {"status": serializers.CharField()}), tags=["system"])
    def get(self, request):
        try:
            connection.ensure_connection()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            cache.get("health")
        except Exception:
            return Response({"status": "unavailable"}, status=503)
        return Response({"status": "ok"})


# In production the documentation is for admins: sign in to the Django admin
# first, or send an access token.
_docs = {
    "authentication_classes": [SessionAuthentication, JWTAuthentication],
    "permission_classes": [AllowAny if settings.DEBUG else IsAdmin],
}


class SchemaView(SpectacularAPIView):
    authentication_classes = _docs["authentication_classes"]
    permission_classes = _docs["permission_classes"]


class DocsView(SpectacularSwaggerView):
    authentication_classes = _docs["authentication_classes"]
    permission_classes = _docs["permission_classes"]
    renderer_classes = [TemplateHTMLRenderer]
