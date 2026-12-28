from django.conf import settings
from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import serializers as drf
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from common.exceptions import ApiError
from common.throttling import LoginGuard, OtpCheckThrottle, OtpRequestThrottle, RegisterThrottle

from . import serializers as s
from . import services
from .models import Role, UserStatus


def set_refresh_cookie(response, token):
    response.set_cookie(
        settings.REFRESH_COOKIE_NAME,
        str(token),
        max_age=int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()),
        path=settings.REFRESH_COOKIE_PATH,
        secure=settings.REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )


def session_response(user, request):
    refresh = services.new_session(user)
    data = {
        "access": str(refresh.access_token),
        "user": s.SessionUserSerializer(user, context={"request": request}).data,
    }
    response = Response(data)
    set_refresh_cookie(response, refresh)
    return response


def check_origin(request):
    """Cookie endpoints only answer the frontend (protects against CSRF)."""
    if request.headers.get("Origin") not in settings.CORS_ALLOWED_ORIGINS:
        raise ApiError("permission_denied", "This origin is not allowed.", 403)


class PublicView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = None

    def validated(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class RegisterView(PublicView):
    serializer_class = s.RegisterSerializer
    throttle_classes = [RegisterThrottle]

    @extend_schema(request=s.RegisterSerializer, responses={202: s.MessageSerializer}, tags=["auth"])
    def post(self, request):
        services.register(**self.validated(request))
        message = "If this email can be registered, a verification code has been sent."
        return Response({"message": message}, status=202)


class VerifyEmailView(PublicView):
    serializer_class = s.EmailCodeSerializer
    throttle_classes = [OtpCheckThrottle]

    @extend_schema(
        request=s.EmailCodeSerializer,
        responses={
            200: OpenApiResponse(
                s.SessionSerializer,
                description='Students are signed in. Teachers get {"status": "pending_approval"}.',
            )
        },
        tags=["auth"],
    )
    def post(self, request):
        user = services.verify_email(**self.validated(request))
        if user.role == Role.TEACHER:
            return Response({"status": user.status})
        return session_response(user, request)


class ResendOtpView(PublicView):
    serializer_class = s.EmailSerializer
    throttle_classes = [OtpRequestThrottle]

    @extend_schema(request=s.EmailSerializer, responses={202: s.MessageSerializer}, tags=["auth"])
    def post(self, request):
        services.resend_verification(self.validated(request)["email"])
        return Response({"message": "If a code is needed, it has been sent."}, status=202)


class LoginView(PublicView):
    serializer_class = s.LoginSerializer

    @extend_schema(request=s.LoginSerializer, responses=s.SessionSerializer, tags=["auth"])
    def post(self, request):
        data = self.validated(request)
        guard = LoginGuard(request, data["email"])
        guard.check()
        try:
            user = services.check_credentials(**data)
        except ApiError as exc:
            if exc.code == "invalid_credentials":
                guard.failed()
            raise
        guard.succeeded()
        return session_response(user, request)


class SessionThrottle(UserRateThrottle):
    """Counts a genuine refresh cookie per user, so people behind one shared
    address do not use up each other's anonymous allowance."""

    def get_cache_key(self, request, view):
        try:
            token = RefreshToken(request.COOKIES.get(settings.REFRESH_COOKIE_NAME, ""))
        except TokenError:
            return None
        return self.cache_format % {"scope": self.scope, "ident": f"session-{token['user_id']}"}


class InvalidSessionThrottle(AnonRateThrottle):
    def get_cache_key(self, request, view):
        if SessionThrottle().get_cache_key(request, view):
            return None
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


@extend_schema(tags=["auth"])
class RefreshView(PublicView):
    throttle_classes = [SessionThrottle, InvalidSessionThrottle]

    @extend_schema(
        request=None, responses=inline_serializer("AccessToken", {"access": drf.CharField(read_only=True)})
    )
    def post(self, request):
        check_origin(request)
        # On failure the cookie is left alone: another tab may just have renewed it.
        refresh = services.rotate_session(request.COOKIES.get(settings.REFRESH_COOKIE_NAME, ""))
        response = Response({"access": str(refresh.access_token)})
        set_refresh_cookie(response, refresh)
        return response


class LogoutView(PublicView):
    @extend_schema(request=None, responses={204: None}, tags=["auth"])
    def post(self, request):
        check_origin(request)
        services.end_session(request.COOKIES.get(settings.REFRESH_COOKIE_NAME, ""))
        response = Response(status=204)
        response.delete_cookie(
            settings.REFRESH_COOKIE_NAME,
            path=settings.REFRESH_COOKIE_PATH,
            samesite=settings.REFRESH_COOKIE_SAMESITE,
        )
        return response


class LogoutAllView(APIView):
    @extend_schema(request=None, responses={204: None}, tags=["auth"])
    def post(self, request):
        services.end_all_sessions(request.user)
        response = Response(status=204)
        response.delete_cookie(
            settings.REFRESH_COOKIE_NAME,
            path=settings.REFRESH_COOKIE_PATH,
            samesite=settings.REFRESH_COOKIE_SAMESITE,
        )
        return response


class ForgotPasswordView(PublicView):
    serializer_class = s.EmailSerializer
    throttle_classes = [OtpRequestThrottle]

    @extend_schema(request=s.EmailSerializer, responses={202: s.MessageSerializer}, tags=["auth"])
    def post(self, request):
        services.request_password_reset(self.validated(request)["email"])
        return Response({"message": "If the account exists, a code has been sent."}, status=202)


class VerifyResetOtpView(PublicView):
    serializer_class = s.EmailCodeSerializer
    throttle_classes = [OtpCheckThrottle]

    @extend_schema(
        request=s.EmailCodeSerializer,
        responses=inline_serializer("ResetToken", {"reset_token": drf.CharField(read_only=True)}),
        tags=["auth"],
    )
    def post(self, request):
        return Response({"reset_token": services.reset_token_for(**self.validated(request))})


class ResetPasswordView(PublicView):
    serializer_class = s.ResetPasswordSerializer
    throttle_classes = [OtpCheckThrottle]

    @extend_schema(request=s.ResetPasswordSerializer, responses=s.MessageSerializer, tags=["auth"])
    def post(self, request):
        data = self.validated(request)
        with transaction.atomic():
            user = services.user_from_token(
                data["reset_token"], "password-reset", settings.RESET_TOKEN_LIFETIME, UserStatus.ACTIVE
            )
            services.set_new_password(user, data["new_password"])
        return Response({"message": "Your password has been changed."})


class AcceptInvitationView(PublicView):
    serializer_class = s.AcceptInvitationSerializer
    throttle_classes = [OtpCheckThrottle]

    @extend_schema(request=s.AcceptInvitationSerializer, responses=s.MessageSerializer, tags=["auth"])
    def post(self, request):
        data = self.validated(request)
        services.accept_invitation(data["uid"], data["token"], data["new_password"])
        return Response({"message": "Your account is active. You can sign in now."})


class SignedInView(APIView):
    serializer_class = None

    def validated(self, request):
        serializer = self.serializer_class(data=request.data, context={"request": request, "user": request.user})
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class PasswordCheckView(SignedInView):
    """Guards endpoints that ask for the current password against guessing."""

    def validated(self, request):
        guard = LoginGuard(request, request.user.email)
        guard.check()
        try:
            return super().validated(request)
        except drf.ValidationError as exc:
            if "current_password" in exc.detail:
                guard.failed()
            raise


class ChangePasswordView(PasswordCheckView):
    serializer_class = s.ChangePasswordSerializer

    @extend_schema(request=s.ChangePasswordSerializer, responses=s.SessionSerializer, tags=["auth"])
    def post(self, request):
        data = self.validated(request)
        with transaction.atomic():
            services.set_new_password(request.user, data["new_password"])
            return session_response(request.user, request)


class ChangeEmailView(PasswordCheckView):
    serializer_class = s.ChangeEmailSerializer
    throttle_classes = [OtpRequestThrottle]

    @extend_schema(request=s.ChangeEmailSerializer, responses={202: s.MessageSerializer}, tags=["auth"])
    def post(self, request):
        services.request_email_change(request.user, self.validated(request)["new_email"])
        return Response({"message": "A code has been sent to the new address."}, status=202)


class ConfirmEmailView(SignedInView):
    serializer_class = s.CodeSerializer
    throttle_classes = [OtpCheckThrottle]

    @extend_schema(request=s.CodeSerializer, responses=s.SessionUserSerializer, tags=["auth"])
    def post(self, request):
        services.confirm_email_change(request.user, self.validated(request)["code"])
        return Response(s.SessionUserSerializer(request.user, context={"request": request}).data)
