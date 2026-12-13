"""Authenticated encryption for FunkGateway configuration backups."""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


MAGIC = b"FGBACKUP"
FORMAT_VERSION = 1

SALT_SIZE = 16
NONCE_SIZE = 12
TAG_SIZE = 16

HEADER_SIZE = len(MAGIC) + 1 + SALT_SIZE + NONCE_SIZE

MAX_PAYLOAD_SIZE = 64 * 1024 * 1024
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 4096


class BackupCryptoError(ValueError):
    """Invalid, damaged or inaccessible backup."""


def _password_bytes(password, *, creating=False):
    if not isinstance(password, str) or not password:
        raise BackupCryptoError("Ein Passwort ist erforderlich.")

    if creating and len(password) < MIN_PASSWORD_LENGTH:
        raise BackupCryptoError(
            "Das Passwort muss mindestens 12 Zeichen enthalten."
        )

    encoded = password.encode("utf-8")

    if len(encoded) > MAX_PASSWORD_BYTES:
        raise BackupCryptoError("Das Passwort ist zu lang.")

    return encoded


def _derive_key(password, salt):
    return Scrypt(
        salt=salt,
        length=32,
        n=2 ** 17,
        r=8,
        p=1,
    ).derive(password)


def encrypt_backup(payload, password):
    """Encrypt an in-memory backup using AES-256-GCM."""

    if not isinstance(payload, bytes):
        raise BackupCryptoError("Ungueltige Sicherungsdaten.")

    if not payload or len(payload) > MAX_PAYLOAD_SIZE:
        raise BackupCryptoError("Ungueltige Sicherungsgroesse.")

    password_bytes = _password_bytes(
        password, creating=True
    )

    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)

    header = (
        MAGIC
        + bytes([FORMAT_VERSION])
        + salt
        + nonce
    )

    key = _derive_key(password_bytes, salt)

    encrypted = AESGCM(key).encrypt(
        nonce, payload, header
    )

    return header + encrypted


def decrypt_backup(blob, password):
    """Authenticate and decrypt a versioned backup."""

    if not isinstance(blob, bytes):
        raise BackupCryptoError("Ungueltige Sicherungsdatei.")

    if not (
        HEADER_SIZE + TAG_SIZE + 1
        <= len(blob)
        <= HEADER_SIZE + MAX_PAYLOAD_SIZE + TAG_SIZE
    ):
        raise BackupCryptoError("Ungueltige Sicherungsgroesse.")

    if not blob.startswith(MAGIC):
        raise BackupCryptoError(
            "Keine FunkGateway-Sicherungsdatei."
        )

    version = blob[len(MAGIC)]

    if version != FORMAT_VERSION:
        raise BackupCryptoError(
            "Nicht unterstuetzte Sicherungsversion."
        )

    password_bytes = _password_bytes(password)

    salt_start = len(MAGIC) + 1
    nonce_start = salt_start + SALT_SIZE

    salt = blob[salt_start:nonce_start]
    nonce = blob[nonce_start:HEADER_SIZE]

    header = blob[:HEADER_SIZE]
    encrypted = blob[HEADER_SIZE:]

    key = _derive_key(password_bytes, salt)

    try:
        return AESGCM(key).decrypt(
            nonce, encrypted, header
        )

    except InvalidTag:
        raise BackupCryptoError(
            "Falsches Passwort oder beschaedigte Sicherung."
        ) from None
