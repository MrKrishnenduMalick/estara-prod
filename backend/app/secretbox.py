"""Encryption at rest for every credential entered in the dashboard.

AES-256-GCM with a key derived per workspace and purpose (HKDF-SHA256) from the deployment's
master key, SECRETS_ENCRYPTION_KEY. The workspace and purpose are also bound as associated
data, so a ciphertext copied into another workspace, or into another field, cannot be opened.

Stored form: v2.<key id>.<base64url nonce+ciphertext>. The key id names the master key, so
masters can be rotated: put the new key in SECRETS_ENCRYPTION_KEY, the previous one(s) in
SECRETS_ENCRYPTION_KEYS_OLD, run `python -m app.provision rotate-secrets`, then remove the
old key."""

from __future__ import annotations

import base64
import hashlib
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.settings import get_settings

VERSION = "v2"


class SecretError(RuntimeError):
    pass


def _masters() -> list[bytes]:
    s = get_settings()
    out = []
    if s.secrets_encryption_key:
        out.append(s.secrets_encryption_key.get_secret_value().encode())
    elif s.environment == "production":
        raise SecretError("SECRETS_ENCRYPTION_KEY is not set on the server")
    else:  # local development only: production refuses to start without a real key
        out.append(b"estara-secretbox:" + s.session_secret.get_secret_value().encode())
    if s.secrets_encryption_keys_old:
        out += [
            k.strip().encode()
            for k in s.secrets_encryption_keys_old.get_secret_value().split(",")
            if k.strip()
        ]
    return out


def key_id(master: bytes) -> str:
    return hashlib.sha256(b"estara-kid:" + master).hexdigest()[:8]


def current_key_id() -> str:
    return key_id(_masters()[0])


def _aad(workspace_id: uuid.UUID, purpose: str) -> bytes:
    return f"{workspace_id}|{purpose}".encode()


def _key(master: bytes, workspace_id: uuid.UUID, purpose: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=workspace_id.bytes, info=purpose.encode()
    ).derive(master)


def seal(value: str, workspace_id: uuid.UUID | None, purpose: str) -> str:
    if workspace_id is None:
        raise SecretError("A secret can only be stored inside a workspace")
    master = _masters()[0]
    nonce = os.urandom(12)
    ct = AESGCM(_key(master, workspace_id, purpose)).encrypt(
        nonce, value.encode(), _aad(workspace_id, purpose)
    )
    return f"{VERSION}.{key_id(master)}.{base64.urlsafe_b64encode(nonce + ct).decode()}"


def open_(token: str, workspace_id: uuid.UUID | None, purpose: str) -> str:
    failed = SecretError(
        "A saved credential can no longer be read (the server's encryption key changed). "
        "Enter it again."
    )
    if workspace_id is None:
        raise failed
    try:
        version, kid, body = token.split(".", 2)
        raw = base64.urlsafe_b64decode(body)
    except ValueError:
        raise failed from None
    if version != VERSION:
        raise failed
    for master in _masters():
        if key_id(master) == kid:
            try:
                return (
                    AESGCM(_key(master, workspace_id, purpose))
                    .decrypt(raw[:12], raw[12:], _aad(workspace_id, purpose))
                    .decode()
                )
            except InvalidTag:
                raise failed from None
    raise failed


def last4(value: str) -> str:
    """What may be shown again after saving: the last four characters of a long secret."""
    return value[-4:] if len(value) >= 12 else ""


def mask(tail: str | None) -> str:
    return "••••••••" + (tail or "")
