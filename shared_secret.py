"""Authenticated encryption for Telegram credentials shared between CyanDeal devices.

The encryption passphrase is entered by the owner on each device. Only the
salt, nonce and AES-GCM ciphertext belong in Firebase; plaintext tokens and
passphrases must never be uploaded.
"""
from __future__ import annotations

import base64
import binascii
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


SCHEMA_VERSION = 1
KDF_NAME = "pbkdf2-hmac-sha256"
CIPHER_NAME = "aes-256-gcm"
KDF_ITERATIONS = 600_000
SALT_BYTES = 16
NONCE_BYTES = 12
KEY_BYTES = 32
MIN_PASSPHRASE_LENGTH = 16
MAX_TOKEN_LENGTH = 4096
_ASSOCIATED_DATA = b"CyanDeal:shared-telegram-bot-token:v1"


class SharedSecretError(ValueError):
    """Raised when a shared credential cannot be safely encrypted/decrypted."""


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: Any, field: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > 16_384:
        raise SharedSecretError(f"Trường mã hóa {field} không hợp lệ.")
    try:
        return base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )
    except (ValueError, binascii.Error) as exc:
        raise SharedSecretError(f"Trường mã hóa {field} không hợp lệ.") from exc


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise SharedSecretError(
            f"Mật khẩu đồng bộ phải có ít nhất {MIN_PASSPHRASE_LENGTH} ký tự."
        )
    if len(passphrase) > 1024:
        raise SharedSecretError("Mật khẩu đồng bộ quá dài.")
    return PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=salt,
        iterations=KDF_ITERATIONS,
    ).derive(passphrase.encode("utf-8"))


def encrypt_shared_bot_token(token: str, passphrase: str) -> dict[str, Any]:
    """Encrypt a Telegram Bot Token; returned mapping is safe for cloud storage."""
    if not isinstance(token, str) or not token.strip():
        raise SharedSecretError("Bot Token Telegram đang trống.")
    if len(token) > MAX_TOKEN_LENGTH:
        raise SharedSecretError("Bot Token Telegram có độ dài không hợp lệ.")
    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    key = _derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(
        nonce, token.encode("utf-8"), _ASSOCIATED_DATA
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "kdf": KDF_NAME,
        "iterations": KDF_ITERATIONS,
        "cipher": CIPHER_NAME,
        "salt": _b64encode(salt),
        "nonce": _b64encode(nonce),
        "ciphertext": _b64encode(ciphertext),
    }


def validate_shared_bot_token_payload(payload: dict[str, Any]) -> bool:
    """Validate the public envelope shape without attempting decryption."""
    if not isinstance(payload, dict):
        raise SharedSecretError("Dữ liệu Bot Token dùng chung không hợp lệ.")
    if (
        payload.get("schema_version") != SCHEMA_VERSION
        or payload.get("kdf") != KDF_NAME
        or payload.get("iterations") != KDF_ITERATIONS
        or payload.get("cipher") != CIPHER_NAME
    ):
        raise SharedSecretError("Phiên bản mã hóa Bot Token không được hỗ trợ.")
    salt = _b64decode(payload.get("salt"), "salt")
    nonce = _b64decode(payload.get("nonce"), "nonce")
    ciphertext = _b64decode(payload.get("ciphertext"), "ciphertext")
    if len(salt) != SALT_BYTES or len(nonce) != NONCE_BYTES:
        raise SharedSecretError("Kích thước dữ liệu mã hóa Bot Token không hợp lệ.")
    if len(ciphertext) < 16 or len(ciphertext) > MAX_TOKEN_LENGTH + 16:
        raise SharedSecretError("Kích thước Bot Token mã hóa không hợp lệ.")
    return True


def decrypt_shared_bot_token(payload: dict[str, Any], passphrase: str) -> str:
    """Decrypt a cloud payload locally; fail closed on malformed/tampered data."""
    validate_shared_bot_token_payload(payload)
    salt = _b64decode(payload.get("salt"), "salt")
    nonce = _b64decode(payload.get("nonce"), "nonce")
    ciphertext = _b64decode(payload.get("ciphertext"), "ciphertext")
    key = _derive_key(passphrase, salt)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _ASSOCIATED_DATA)
        token = plaintext.decode("utf-8")
    except (InvalidTag, UnicodeDecodeError) as exc:
        raise SharedSecretError(
            "Không giải mã được Bot Token. Mật khẩu có thể sai hoặc dữ liệu đã bị thay đổi."
        ) from exc
    if not token.strip():
        raise SharedSecretError("Bot Token sau giải mã đang trống.")
    return token
