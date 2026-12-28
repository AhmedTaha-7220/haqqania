from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from rest_framework_simplejwt import authentication
from rest_framework_simplejwt.exceptions import ExpiredTokenError, InvalidToken, TokenError
from rest_framework_simplejwt.tokens import AccessToken

from .exceptions import ApiError


class JWTAuthentication(authentication.JWTAuthentication):
    """Loads the user on every request, so a suspended account is blocked at once."""

    def get_validated_token(self, raw_token):
        try:
            return AccessToken(raw_token)
        except ExpiredTokenError as exc:
            raise ApiError("token_expired", "Your session has expired.", 401) from exc
        except TokenError as exc:
            raise InvalidToken() from exc


class JWTScheme(SimpleJWTScheme):
    target_class = "common.authentication.JWTAuthentication"
    name = "bearerAuth"
