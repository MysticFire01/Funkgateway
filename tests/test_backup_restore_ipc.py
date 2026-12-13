"""Tests for private restore message framing and validation."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from types import MappingProxyType

from funkgateway.backup_coordinator import PreparedRestore
from funkgateway.config_backup import BackupError

from funkgateway.backup_restore_ipc import (
    IPC_MAGIC,
    HEADER,
    MAX_MESSAGE_SIZE,
    RestoreIPCError,
    encode_restore_request,
    decode_restore_request,
    write_restore_message,
    read_restore_message,
)


class BackupRestoreIPCTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.target = Path(self.temp.name)
        self.target.chmod(0o700)

        self.options = {
            "confirmed": True,
            "acknowledge_warnings": False,
            "restore_zello": False,
            "overwrite_zello": False,
            "automatic_cleanup": False,
            "retention_count": 3,
        }

        self.files = {
            "config.json": b'{"test":true}',
        }

    def prepared(self, warnings=(), credentials=None):
        return PreparedRestore(
            target=self.target,
            application_version="0.6.132",
            created_at="2026-12-12T12:00:00+00:00",
            file_count=len(self.files),
            total_size=sum(map(len, self.files.values())),
            warnings=tuple(warnings),
            has_mumble_settings=False,
            files=MappingProxyType(dict(self.files)),
            zello_credentials=credentials,
        )

    def encode(self, **kwargs):
        return encode_restore_request(
            self.prepared(**kwargs),
            self.options,
        )

    def decode(self, payload):
        return decode_restore_request(
            payload,
            self.target,
        )

    def modify(self, callback):
        message = json.loads(self.encode())
        callback(message)
        return json.dumps(message).encode()

    def test_roundtrip(self):
        prepared, options = self.decode(self.encode())

        self.assertEqual(prepared.files, self.files)
        self.assertEqual(options, self.options)
        self.assertEqual(prepared.target, self.target)

    def test_received_files_immutable(self):
        prepared, _ = self.decode(self.encode())

        with self.assertRaises(TypeError):
            prepared.files["config.json"] = b"{}"

    def test_unconfirmed_request_rejected(self):
        self.options["confirmed"] = False

        with self.assertRaises(RestoreIPCError):
            self.encode()

    def test_invalid_option_type_rejected(self):
        self.options["automatic_cleanup"] = "yes"

        with self.assertRaises(RestoreIPCError):
            self.encode()

    def test_invalid_retention_rejected(self):
        self.options["retention_count"] = 101

        with self.assertRaises(RestoreIPCError):
            self.encode()

    def test_overwrite_requires_zello_restore(self):
        self.options["overwrite_zello"] = True

        with self.assertRaises(RestoreIPCError):
            self.encode()

    def test_wrong_target_rejected(self):
        with self.assertRaises(RestoreIPCError):
            decode_restore_request(
                self.encode(),
                self.target / "other",
            )

    def test_unmanaged_filename_rejected(self):
        payload = self.modify(
            lambda msg: msg["files"].update({
                "../outside.json": "e30=",
            })
        )

        with self.assertRaises(BackupError):
            self.decode(payload)

    def test_invalid_base64_rejected(self):
        payload = self.modify(
            lambda msg: msg["files"].update({
                "config.json": "!!!",
            })
        )

        with self.assertRaises(RestoreIPCError):
            self.decode(payload)

    def test_invalid_configuration_rejected(self):
        payload = self.modify(
            lambda msg: msg["files"].update({
                "config.json": "bm90IGpzb24=",
            })
        )

        with self.assertRaises(BackupError):
            self.decode(payload)

    def test_unknown_ipc_version_rejected(self):
        payload = self.modify(
            lambda msg: msg.update(version=999)
        )

        with self.assertRaises(RestoreIPCError):
            self.decode(payload)

    def test_duplicate_json_keys_rejected(self):
        with self.assertRaises(RestoreIPCError):
            self.decode(
                b'{"version":1,"version":2}'
            )

    def test_warnings_require_acknowledgement(self):
        warning = {
            "config": "config.json",
            "field": "banner_path",
            "reason": "missing",
        }

        with self.assertRaises(RestoreIPCError):
            self.encode(warnings=(warning,))

    def test_acknowledged_warnings_preserved(self):
        self.options["acknowledge_warnings"] = True

        warning = {
            "config": "config.json",
            "field": "banner_path",
            "reason": "missing",
        }

        prepared, _ = self.decode(
            self.encode(warnings=(warning,))
        )

        self.assertEqual(
            dict(prepared.warnings[0]),
            warning,
        )

    def test_unselected_credentials_not_transmitted(self):
        payload = self.encode(
            credentials=b"artificial-secret"
        )

        message = json.loads(payload)

        self.assertIsNone(message["zello_credentials"])

        prepared, _ = self.decode(payload)

        self.assertIsNone(prepared.zello_credentials)

    def test_selected_credentials_roundtrip(self):
        self.options["restore_zello"] = True

        self.files["config.json"] = (
            b'{"zello":{"username":"TestUser"}}'
        )

        credentials = json.dumps({
            "username": "TestUser",
            "password": "artificial-password",
            "token": "",
        }).encode()

        prepared, _ = self.decode(
            self.encode(credentials=credentials)
        )

        self.assertEqual(
            prepared.zello_credentials,
            credentials,
        )

    def test_frame_roundtrip(self):
        stream = io.BytesIO()
        payload = self.encode()

        write_restore_message(stream, payload)

        stream.seek(0)

        self.assertEqual(
            read_restore_message(stream),
            payload,
        )

    def test_incomplete_header_rejected(self):
        with self.assertRaises(RestoreIPCError):
            read_restore_message(io.BytesIO(b"short"))

    def test_incomplete_payload_rejected(self):
        stream = io.BytesIO(
            HEADER.pack(IPC_MAGIC, 100) + b"short"
        )

        with self.assertRaises(RestoreIPCError):
            read_restore_message(stream)

    def test_oversized_frame_rejected(self):
        stream = io.BytesIO(
            HEADER.pack(
                IPC_MAGIC,
                MAX_MESSAGE_SIZE + 1,
            )
        )

        with self.assertRaises(RestoreIPCError):
            read_restore_message(stream)

    def test_invalid_magic_rejected(self):
        stream = io.BytesIO(
            HEADER.pack(b"INVALID!", 2) + b"{}"
        )

        with self.assertRaises(RestoreIPCError):
            read_restore_message(stream)

    def test_real_private_process_pipe(self):
        payload = self.encode()

        child_code = (
            "import sys; "
            "from funkgateway.backup_restore_ipc "
            "import read_restore_message, "
            "decode_restore_request; "
            "data = read_restore_message(sys.stdin.buffer); "
            "prepared, options = "
            "decode_restore_request(data, sys.argv[1]); "
            "assert prepared.files['config.json'] "
            "== b'{\"test\":true}'; "
            "print('IPC_OK')"
        )

        stream = io.BytesIO()
        write_restore_message(stream, payload)

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                child_code,
                str(self.target),
            ],
            input=stream.getvalue(),
            capture_output=True,
            check=True,
            timeout=30,
        )

        self.assertEqual(
            result.stdout.strip(),
            b"IPC_OK",
        )

    def test_no_configuration_written(self):
        self.decode(self.encode())

        self.assertEqual(
            list(self.target.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
