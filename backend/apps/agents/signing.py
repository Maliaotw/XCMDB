"""Agent 簽章：HMAC-SHA256 over method, path, timestamp, nonce and the body's SHA-256.

The same canonical string is built by the agent (agent/xcmdb_agent/signing.py); a test checks both
sides produce the same signature for a fixed vector.

Each agent's secret is derived, not stored: HMAC(AGENT_MASTER_KEY, "xcmdb-agent:<key_id>:<salt>").
A copy of the database alone can't forge a report; rotating an agent's key means a new salt.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from django.conf import settings

HEADER_KEY = "X-XCMDB-Agent"
HEADER_TS = "X-XCMDB-Timestamp"
HEADER_NONCE = "X-XCMDB-Nonce"
HEADER_SIG = "X-XCMDB-Signature"


def canonical(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    return "\n".join([method.upper(), path, timestamp, nonce, hashlib.sha256(body).hexdigest()]).encode()


def signature(secret: str, method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    return hmac.new(secret.encode(), canonical(method, path, timestamp, nonce, body), hashlib.sha256).hexdigest()


def master_key() -> bytes:
    return (getattr(settings, "AGENT_MASTER_KEY", "") or settings.SECRET_KEY).encode()


def derive_secret(key_id: str, salt: str) -> str:
    return hmac.new(master_key(), f"xcmdb-agent:{key_id}:{salt}".encode(), hashlib.sha256).hexdigest()


def new_key() -> tuple[str, str]:
    """(key_id, salt) for a new agent."""
    return f"agt_{secrets.token_hex(8)}", secrets.token_hex(16)


def sign_headers(key_id: str, secret: str, method: str, path: str, body: bytes, now: float | None = None) -> dict:
    """Used by the simulated agents and the tests; the real agent has its own copy."""
    ts = str(int(now if now is not None else time.time()))
    nonce = secrets.token_hex(16)
    return {
        HEADER_KEY: key_id,
        HEADER_TS: ts,
        HEADER_NONCE: nonce,
        HEADER_SIG: signature(secret, method, path, ts, nonce, body),
    }
