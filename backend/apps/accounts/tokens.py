"""API Token：產生、驗證. The token text is `xcmdb_<8 hex prefix>_<32 bytes urlsafe>`."""

from __future__ import annotations

import hashlib
import secrets

from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import ApiToken

KEYWORD = "Token"
PREFIX = "xcmdb_"


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def generate() -> tuple[str, str]:
    """(prefix, full token)."""
    prefix = secrets.token_hex(4)
    return prefix, f"{PREFIX}{prefix}_{secrets.token_urlsafe(32)}"


class ApiTokenAuthentication(authentication.BaseAuthentication):
    keyword = KEYWORD

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split()
        if not header or header[0].lower() != self.keyword.lower().encode():
            return None
        if len(header) != 2:
            raise exceptions.AuthenticationFailed("Token 格式不對")
        raw = header[1].decode(errors="replace")
        token = (
            ApiToken.objects.select_related("user", "node").filter(digest=digest(raw)).first()
            if raw.startswith(PREFIX)
            else None
        )
        if token is None or not token.active or not token.user.is_active:
            raise exceptions.AuthenticationFailed("Token 無效、已過期或已撤銷")
        now = timezone.now()
        if token.last_used_at is None or (now - token.last_used_at).total_seconds() > 60:
            ApiToken.objects.filter(pk=token.pk).update(last_used_at=now)
        user = token.user
        user._xcmdb_token = token  # rbac.services.scope_for intersects every grant with this
        return user, token

    def authenticate_header(self, request):
        return self.keyword
