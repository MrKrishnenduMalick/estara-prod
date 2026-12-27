"""Time-based one-time codes (RFC 6238, SHA-1, 6 digits, 30 seconds) for the built-in sign-in.
With Supabase Auth, Supabase runs MFA and this module is not used."""

from __future__ import annotations

import base64
import hmac
import os
import struct
import time
from urllib.parse import quote

STEP, DIGITS, WINDOW = 30, 6, 1


def new_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode()


def _code(secret: str, step: int) -> str:
    digest = hmac.digest(base64.b32decode(secret), struct.pack(">Q", step), "sha1")
    at = digest[-1] & 0x0F
    n = struct.unpack(">I", digest[at : at + 4])[0] & 0x7FFFFFFF
    return str(n % 10**DIGITS).zfill(DIGITS)


def code_at(secret: str, when: float | None = None) -> str:
    return _code(secret, int((when or time.time()) // STEP))


def verify(secret: str, code: str, last_step: int | None = None) -> int | None:
    """The time step the code belongs to, or None. A step already used is refused."""
    code = (code or "").strip().replace(" ", "")
    now = int(time.time() // STEP)
    for step in range(now - WINDOW, now + WINDOW + 1):
        if hmac.compare_digest(_code(secret, step), code) and (
            last_step is None or step > last_step
        ):
            return step
    return None


def uri(secret: str, email: str) -> str:
    return (
        f"otpauth://totp/ESTARA:{quote(email)}?secret={secret}&issuer=ESTARA"
        f"&algorithm=SHA1&digits={DIGITS}&period={STEP}"
    )
