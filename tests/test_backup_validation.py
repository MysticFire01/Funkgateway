"""Certificate and media validation with artificial data."""

import io
import unittest
import wave

from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import (
    hashes, serialization,
)
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from funkgateway.backup_validation import (
    BackupValidationError,
    validate_certificate_pair,
    validate_wav,
    validate_image,
)


class BackupValidationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.now = datetime.now(timezone.utc)

        cls.key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )

        other = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )

        cls.private = cls.key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )

        cls.other_private = other.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )

    def certificate(self, start=-1, end=1):
        name = x509.Name([
            x509.NameAttribute(
                NameOID.COMMON_NAME,
                "Artificial Backup Test",
            ),
        ])

        return (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(
                self.now + timedelta(days=start)
            )
            .not_valid_after(
                self.now + timedelta(days=end)
            )
            .sign(self.key, hashes.SHA256())
            .public_bytes(serialization.Encoding.PEM)
        )

    def wav_data(
        self,
        channels=1,
        width=2,
        rate=16000,
        frames=160,
    ):
        buffer = io.BytesIO()

        with wave.open(buffer, "wb") as audio:
            audio.setnchannels(channels)
            audio.setsampwidth(width)
            audio.setframerate(rate)
            audio.writeframes(
                bytes(frames * channels * width)
            )

        return buffer.getvalue()

    def image_data(self, width=32, height=16, fmt="PNG"):
        image = QImage(
            width,
            height,
            QImage.Format.Format_RGB32,
        )

        image.fill(0xff336699)

        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)

        self.assertTrue(image.save(buffer, fmt))

        data = bytes(buffer.data())
        buffer.close()

        return data

    def test_valid_certificate_pair(self):
        self.assertEqual(
            validate_certificate_pair(
                self.certificate(),
                self.private,
                now=self.now,
            ),
            [],
        )

    def test_mismatched_private_key(self):
        with self.assertRaises(BackupValidationError):
            validate_certificate_pair(
                self.certificate(),
                self.other_private,
            )

    def test_invalid_certificate(self):
        with self.assertRaises(BackupValidationError):
            validate_certificate_pair(
                b"broken",
                self.private,
            )

    def test_invalid_private_key(self):
        with self.assertRaises(BackupValidationError):
            validate_certificate_pair(
                self.certificate(),
                b"broken",
            )

    def test_expired_certificate_warning(self):
        self.assertEqual(
            validate_certificate_pair(
                self.certificate(-10, -1),
                self.private,
                now=self.now,
            ),
            ["certificate_expired"],
        )

    def test_future_certificate_warning(self):
        self.assertEqual(
            validate_certificate_pair(
                self.certificate(1, 10),
                self.private,
                now=self.now,
            ),
            ["certificate_not_yet_valid"],
        )

    def test_valid_mono_wav(self):
        result = validate_wav(self.wav_data())

        self.assertEqual(result["channels"], 1)
        self.assertEqual(result["sample_rate"], 16000)
        self.assertEqual(result["frames"], 160)

    def test_valid_stereo_wav(self):
        result = validate_wav(
            self.wav_data(channels=2, rate=48000)
        )

        self.assertEqual(result["channels"], 2)

    def test_supported_pcm_widths(self):
        for width in (1, 2, 3, 4):
            with self.subTest(width=width):
                result = validate_wav(
                    self.wav_data(width=width)
                )

                self.assertEqual(
                    result["sample_width"],
                    width,
                )

    def test_invalid_wav(self):
        with self.assertRaises(BackupValidationError):
            validate_wav(b"not audio")

    def test_truncated_wav(self):
        data = self.wav_data()

        with self.assertRaises(BackupValidationError):
            validate_wav(data[:-10])

    def test_empty_wav(self):
        with self.assertRaises(BackupValidationError):
            validate_wav(
                self.wav_data(frames=0)
            )

    def test_invalid_audio_channels(self):
        with self.assertRaises(BackupValidationError):
            validate_wav(
                self.wav_data(channels=3)
            )

    def test_invalid_audio_rate(self):
        with self.assertRaises(BackupValidationError):
            validate_wav(
                self.wav_data(rate=1000)
            )

    def test_valid_png(self):
        result = validate_image(
            self.image_data(),
            ".png",
        )

        self.assertEqual(result["width"], 32)
        self.assertEqual(result["height"], 16)

    def test_valid_jpeg(self):
        result = validate_image(
            self.image_data(fmt="JPEG"),
            ".jpg",
        )

        self.assertEqual(
            result["format"],
            "jpeg",
        )

    def test_valid_bmp(self):
        result = validate_image(
            self.image_data(fmt="BMP"),
            ".bmp",
        )

        self.assertEqual(
            result["format"],
            "bmp",
        )

    def test_wrong_image_extension(self):
        with self.assertRaises(BackupValidationError):
            validate_image(
                self.image_data(),
                ".jpg",
            )

    def test_invalid_image(self):
        with self.assertRaises(BackupValidationError):
            validate_image(
                b"broken image",
                ".png",
            )

    def test_excessive_image_dimensions(self):
        with self.assertRaises(BackupValidationError):
            validate_image(
                self.image_data(
                    width=8193,
                    height=1,
                ),
                ".png",
            )

    def test_unsupported_image_format(self):
        with self.assertRaises(BackupValidationError):
            validate_image(
                self.image_data(),
                ".svg",
            )


if __name__ == "__main__":
    unittest.main()
