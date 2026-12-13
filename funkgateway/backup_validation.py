"""Content validation for portable backup files."""

import io
import wave

from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImageReader

from .config_backup import BackupError, MAX_FILE_SIZE


MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_PIXELS = 20_000_000

IMAGE_FORMATS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".bmp": "bmp",
}


class BackupValidationError(BackupError):
    """Invalid certificate or media content."""


def _check_payload(data):
    if (
        not isinstance(data, bytes)
        or not 1 <= len(data) <= MAX_FILE_SIZE
    ):
        raise BackupValidationError(
            "Ungueltige Dateigroesse."
        )


def validate_certificate_pair(
    certificate_data,
    private_key_data,
    *,
    now=None,
):
    """Validate a Mumble identity entirely in memory."""

    _check_payload(certificate_data)
    _check_payload(private_key_data)

    try:
        certificate = x509.load_pem_x509_certificate(
            certificate_data
        )

        key = serialization.load_pem_private_key(
            private_key_data,
            password=None,
        )

        certificate_public = (
            certificate.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )

        key_public = key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    except Exception:
        raise BackupValidationError(
            "Ungueltiges Zertifikat oder privater Schluessel."
        ) from None

    if certificate_public != key_public:
        raise BackupValidationError(
            "Zertifikat und Schluessel passen nicht zusammen."
        )

    if now is None:
        now = datetime.now(timezone.utc)

    warnings = []

    if now < certificate.not_valid_before_utc:
        warnings.append("certificate_not_yet_valid")

    if now > certificate.not_valid_after_utc:
        warnings.append("certificate_expired")

    return warnings


def validate_wav(data):
    """Validate a complete uncompressed PCM WAV payload."""

    _check_payload(data)

    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            channels = audio.getnchannels()
            width = audio.getsampwidth()
            rate = audio.getframerate()
            frames = audio.getnframes()

            if (
                audio.getcomptype() != "NONE"
                or channels not in (1, 2)
                or width not in (1, 2, 3, 4)
                or not 8000 <= rate <= 192000
                or frames < 1
            ):
                raise BackupValidationError(
                    "Nicht unterstuetztes WAV-Format."
                )

            frame_size = channels * width

            if frames * frame_size > len(data):
                raise BackupValidationError(
                    "Unvollstaendige WAV-Daten."
                )

            remaining = frames

            while remaining:
                count = min(remaining, 4096)
                chunk = audio.readframes(count)

                if len(chunk) != count * frame_size:
                    raise BackupValidationError(
                        "Unvollstaendige WAV-Audiodaten."
                    )

                remaining -= count

            return {
                "channels": channels,
                "sample_width": width,
                "sample_rate": rate,
                "frames": frames,
            }

    except BackupValidationError:
        raise

    except (wave.Error, EOFError, ValueError, OSError):
        raise BackupValidationError(
            "Ungueltige WAV-Datei."
        ) from None


def validate_image(data, suffix):
    """Validate a bounded raster image using Qt."""

    _check_payload(data)

    expected = IMAGE_FORMATS.get(suffix.lower())

    if expected is None:
        raise BackupValidationError(
            "Nicht unterstuetztes Bildformat."
        )

    buffer = QBuffer()
    buffer.setData(QByteArray(data))

    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise BackupValidationError(
            "Bilddaten nicht lesbar."
        )

    try:
        reader = QImageReader(buffer)
        reader.setDecideFormatFromContent(True)

        if not reader.canRead():
            raise BackupValidationError(
                "Bilddaten nicht lesbar."
            )

        actual = bytes(
            reader.format()
        ).decode("ascii").lower()

        if actual != expected:
            raise BackupValidationError(
                "Bildformat stimmt nicht mit Dateityp ueberein."
            )

        size = reader.size()
        width = size.width()
        height = size.height()

        if (
            not 1 <= width <= MAX_IMAGE_DIMENSION
            or not 1 <= height <= MAX_IMAGE_DIMENSION
            or width * height > MAX_IMAGE_PIXELS
        ):
            raise BackupValidationError(
                "Unzulaessige Bildabmessungen."
            )

        image = reader.read()

        if image.isNull():
            raise BackupValidationError(
                "Bild konnte nicht dekodiert werden."
            )

        if (
            image.width() != width
            or image.height() != height
        ):
            raise BackupValidationError(
                "Inkonsistente Bildabmessungen."
            )

        return {
            "format": actual,
            "width": width,
            "height": height,
        }

    finally:
        buffer.close()


# Complete certificate and media inventory validation.

from pathlib import PurePosixPath

from .backup_mumble_settings import read_mumble_settings


def validate_backup_contents(files):
    """Validate managed media and Mumble identities without disk writes."""

    certificates = {}
    private_keys = {}
    warnings = []

    for name, data in sorted(files.items()):

        if name.startswith("mumble_certificates/"):
            filename = PurePosixPath(name).name

            if filename.endswith(".cert.pem"):
                identity = filename.removesuffix(".cert.pem")
                certificates[identity] = data

            elif filename.endswith(".key.pem"):
                identity = filename.removesuffix(".key.pem")
                private_keys[identity] = data

            else:
                raise BackupValidationError(
                    "Unbekannte Zertifikatsdatei."
                )

        elif name == "rufzeichen.wav" or name.startswith("assets/"):
            suffix = PurePosixPath(name).suffix.lower()

            try:
                if suffix == ".wav":
                    validate_wav(data)
                else:
                    validate_image(data, suffix)

            except BackupValidationError as exc:
                raise BackupValidationError(
                    "Ungueltige Mediendatei: " + name
                ) from exc

    if set(certificates) != set(private_keys):
        raise BackupValidationError(
            "Unvollstaendige Mumble-Zertifikatspaare."
        )

    for identity in sorted(certificates):
        reasons = validate_certificate_pair(
            certificates[identity],
            private_keys[identity],
        )

        for reason in reasons:
            warnings.append({
                "category": "certificate",
                "name": identity,
                "reason": reason,
            })

    if "native-mumble.ini" in files:
        settings = read_mumble_settings(
            files["native-mumble.ini"]
        )

        selected = settings.get("certificate_id", "")

        if selected and selected not in certificates:
            warnings.append({
                "category": "certificate",
                "name": selected,
                "reason": "selected_certificate_missing",
            })

    return warnings
