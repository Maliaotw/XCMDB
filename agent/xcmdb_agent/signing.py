"""Request signing. Must match backend/apps/agents/signing.py (a backend test checks a fixed vector).

    signature = HMAC-SHA256(secret, METHOD \\n PATH \\n TIMESTAMP \\n NONCE \\n sha256(body))
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time


def canonical(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    return "\n".join([method.upper(), path, timestamp, nonce, hashlib.sha256(body).hexdigest()]).encode()


def signature(secret: str, method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    return hmac.new(secret.encode(), canonical(method, path, timestamp, nonce, body), hashlib.sha256).hexdigest()


def headers(key_id: str, secret: str, method: str, path: str, body: bytes, now: float | None = None) -> dict:
    ts = str(int(now if now is not None else time.time()))
    nonce = secrets.token_hex(16)
    return {
        "X-XCMDB-Agent": key_id,
        "X-XCMDB-Timestamp": ts,
        "X-XCMDB-Nonce": nonce,
        "X-XCMDB-Signature": signature(secret, method, path, ts, nonce, body),
        "Content-Type": "application/json",
    }
