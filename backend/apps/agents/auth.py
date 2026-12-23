"""DRF authentication for agent reports: no user, no JWT; `request.auth` is the Agent."""

from __future__ import annotations

import hmac
import re
import time

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction
from rest_framework import authentication, exceptions, permissions

from . import signing
from .models import Agent, AgentNonce


def refused(message: str) -> exceptions.AuthenticationFailed:
    # Its own code, so the API's generic 「登入資訊無效」 doesn't hide why an agent was turned away.
    return exceptions.AuthenticationFailed(message, code="agent_refused")


TS_RE = re.compile(r"[0-9]{1,12}")  # ASCII digits only: str.isdigit() also takes "²", and int() then fails
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class AgentSignatureAuthentication(authentication.BaseAuthentication):
    """Order matters: the signature is checked before the nonce is stored, so someone without the
    secret can't burn nonces; the nonce insert is the replay check (unique in PostgreSQL)."""

    def authenticate(self, request):
        meta = request.META
        key_id = meta.get("HTTP_X_XCMDB_AGENT")
        if not key_id:
            return None
        ts = meta.get("HTTP_X_XCMDB_TIMESTAMP", "")
        nonce = meta.get("HTTP_X_XCMDB_NONCE", "")
        sig = meta.get("HTTP_X_XCMDB_SIGNATURE", "")
        if not TS_RE.fullmatch(ts) or not NONCE_RE.match(nonce) or not re.fullmatch(r"[0-9a-f]{64}", sig):
            raise refused("簽章標頭不完整")
        skew = abs(time.time() - int(ts))
        if skew > settings.AGENT_MAX_SKEW_SECONDS:
            raise refused("時間戳超出允許範圍（請校正時鐘）")
        body = request.body  # read before DRF parses it; Django caches it
        if len(body) > settings.AGENT_MAX_BODY_BYTES:
            raise refused("回報內容太大")
        agent = Agent.objects.select_related("resource").filter(key_id=key_id, revoked_at=None).first()
        # Same message for unknown key, revoked key and bad signature: no oracle for key ids.
        if agent is None:
            raise refused("簽章不符")
        expected = signing.signature(
            signing.derive_secret(agent.key_id, agent.salt), request.method, request.path, ts, nonce, body
        )
        if not hmac.compare_digest(expected, sig):
            raise refused("簽章不符")
        try:
            with transaction.atomic():
                AgentNonce.objects.create(agent=agent, nonce=nonce)
        except IntegrityError:
            raise refused("重複的請求（nonce 已使用過）") from None
        return AnonymousUser(), agent

    def authenticate_header(self, request):
        return "XCMDB-HMAC"


class IsAgent(permissions.BasePermission):
    message = "只接受 agent 簽章"

    def has_permission(self, request, view):
        return isinstance(request.auth, Agent)
