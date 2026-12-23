"""The only module that knows we use simplejwt.

If simplejwt stops tracking Django releases, swap the internals here (PyJWT or sessions)
and nothing else in the codebase has to change.
"""

import contextlib
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from rest_framework import exceptions
from rest_framework_simplejwt import authentication
from rest_framework_simplejwt.exceptions import TokenBackendError, TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken


class JWTAuthentication(authentication.JWTAuthentication):
    """`Authorization: Bearer <access>`; returns 401 with a problem body on bad tokens."""


class RefreshReused(exceptions.AuthenticationFailed):
    """A refresh token that was already rotated. Often it's the same browser racing itself (two tabs,
    a reload mid-refresh) and holds the newer cookie already, so the response must not delete it."""


@dataclass(frozen=True)
class TokenPair:
    access: str
    refresh: str


def issue_tokens(user) -> TokenPair:
    refresh = RefreshToken.for_user(user)
    return TokenPair(access=str(refresh.access_token), refresh=str(refresh))


def rotate(refresh_token: str) -> TokenPair:
    """Return a new pair and blacklist the old refresh token (reuse → 401)."""
    try:
        old = RefreshToken(refresh_token)
        user_id = old[settings.SIMPLE_JWT.get("USER_ID_CLAIM", "user_id")]
    except TokenError as exc:
        if _was_rotated(refresh_token):
            raise RefreshReused("登入已過期，請重新登入") from exc
        raise exceptions.AuthenticationFailed("登入已過期，請重新登入") from exc

    # Check-and-blacklist under a row lock, so two concurrent refreshes with the same token
    # can't both succeed (a stolen token raced against the real one).
    with transaction.atomic():
        outstanding = OutstandingToken.objects.select_for_update(of=("self",)).filter(jti=old["jti"]).first()
        if outstanding is None:
            raise exceptions.AuthenticationFailed("登入已過期，請重新登入")
        if BlacklistedToken.objects.filter(token=outstanding).exists():
            raise RefreshReused("登入已過期，請重新登入")
        BlacklistedToken.objects.create(token=outstanding)

    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        raise exceptions.AuthenticationFailed("帳號已停用")
    return issue_tokens(user)


def _was_rotated(refresh_token: str) -> bool:
    """A well-signed, unexpired token that is only refused because it is on the blacklist."""
    from rest_framework_simplejwt.state import token_backend

    try:
        payload = token_backend.decode(refresh_token, verify=True)  # signature and expiry, no blacklist
    except (TokenBackendError, TokenError):
        return False
    return BlacklistedToken.objects.filter(token__jti=payload.get("jti", "")).exists()


def revoke(refresh_token: str | None) -> None:
    if not refresh_token:
        return
    with contextlib.suppress(TokenError):
        RefreshToken(refresh_token).blacklist()


def set_refresh_cookie(response, refresh_token: str) -> None:
    response.set_cookie(
        settings.REFRESH_COOKIE_NAME,
        refresh_token,
        max_age=int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()),
        httponly=True,
        secure=settings.REFRESH_COOKIE_SECURE,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
        path=settings.REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response) -> None:
    response.delete_cookie(
        settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )
