"""Tests for durable restore transaction metadata."""

import hashlib
import os
import stat
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from funkgateway.backup_journal import (
    JOURNAL_FILENAME,
    RestoreJournalError,
    build_journal,
    validate_journal,
    read_journal,
    create_journal,
    change_journal_state,
)

from funkgateway.config_backup import BackupError


class BackupJournalTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.path = self.root / JOURNAL_FILENAME

        self.secret = b"artificial-private-config"

        self.originals = {
            "config.json": (self.secret, 0o600),
            "profiles/Test.json": None,
        }

        self.journal = build_journal(
            ".fgrestore-rollback-test123",
            self.originals,
            ["profiles"],
        )

    def test_initial_state(self):
        self.assertEqual(self.journal["state"], "PREPARED")

    def test_original_checksum(self):
        entry = self.journal["entries"][0]

        self.assertEqual(
            entry["sha256"],
            hashlib.sha256(self.secret).hexdigest(),
        )

        self.assertEqual(entry["size"], len(self.secret))

    def test_new_file_metadata(self):
        entry = self.journal["entries"][1]

        self.assertFalse(entry["existed"])
        self.assertIsNone(entry["sha256"])
        self.assertIsNone(entry["mode"])

    def test_no_configuration_content_in_journal(self):
        create_journal(self.root, self.journal)

        self.assertNotIn(self.secret, self.path.read_bytes())

    def test_missing_journal(self):
        self.assertIsNone(read_journal(self.root))

    def test_roundtrip(self):
        create_journal(self.root, self.journal)

        self.assertEqual(
            read_journal(self.root),
            self.journal,
        )

    def test_private_permissions(self):
        create_journal(self.root, self.journal)

        self.assertEqual(
            stat.S_IMODE(self.path.stat().st_mode),
            0o600,
        )

    def test_existing_journal_not_overwritten(self):
        create_journal(self.root, self.journal)

        before = self.path.read_bytes()

        with self.assertRaises(RestoreJournalError):
            create_journal(self.root, self.journal)

        self.assertEqual(self.path.read_bytes(), before)

    def test_successful_state_transitions(self):
        create_journal(self.root, self.journal)

        change_journal_state(self.root, "APPLYING")
        change_journal_state(self.root, "COMMITTED")

        self.assertEqual(
            read_journal(self.root)["state"],
            "COMMITTED",
        )

    def test_rollback_state_transition(self):
        create_journal(self.root, self.journal)

        change_journal_state(self.root, "APPLYING")
        change_journal_state(self.root, "ROLLING_BACK")
        change_journal_state(self.root, "ROLLING_BACK")

        self.assertEqual(
            read_journal(self.root)["state"],
            "ROLLING_BACK",
        )

    def test_invalid_state_transition(self):
        create_journal(self.root, self.journal)

        with self.assertRaises(RestoreJournalError):
            change_journal_state(self.root, "COMMITTED")

        self.assertEqual(
            read_journal(self.root)["state"],
            "PREPARED",
        )

    def test_committed_state_is_terminal(self):
        create_journal(self.root, self.journal)

        change_journal_state(self.root, "APPLYING")
        change_journal_state(self.root, "COMMITTED")

        with self.assertRaises(RestoreJournalError):
            change_journal_state(self.root, "ROLLING_BACK")

    def test_invalid_version(self):
        self.journal["version"] = 99

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_invalid_rollback_path(self):
        self.journal["rollback"] = "../outside"

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_invalid_entry_path(self):
        self.journal["entries"][0]["path"] = "../outside"

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_duplicate_entry_rejected(self):
        self.journal["entries"].append(
            dict(self.journal["entries"][0])
        )

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_invalid_checksum_rejected(self):
        self.journal["entries"][0]["sha256"] = "invalid"

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_invalid_new_directory(self):
        self.journal["new_directories"] = ["../outside"]

        with self.assertRaises(BackupError):
            validate_journal(self.journal)

    def test_corrupted_journal_rejected(self):
        self.path.write_bytes(b"invalid")
        self.path.chmod(0o600)

        with self.assertRaises(RestoreJournalError):
            read_journal(self.root)

    def test_symlink_journal_rejected(self):
        outside = self.root / "outside"
        outside.write_bytes(b"unchanged")

        self.path.symlink_to(outside)

        with self.assertRaises(RestoreJournalError):
            create_journal(self.root, self.journal)

        self.assertEqual(outside.read_bytes(), b"unchanged")

    def test_hardlink_journal_rejected(self):
        outside = self.root / "outside"
        outside.write_bytes(b"unchanged")
        outside.chmod(0o600)

        os.link(outside, self.path)

        with self.assertRaises(RestoreJournalError):
            read_journal(self.root)

    def test_insecure_root_rejected(self):
        self.root.chmod(0o775)

        try:
            with self.assertRaises(RestoreJournalError):
                create_journal(self.root, self.journal)
        finally:
            self.root.chmod(0o700)

    def test_failed_state_update_preserves_previous_journal(self):
        create_journal(self.root, self.journal)

        with patch(
            "funkgateway.backup_journal.os.replace",
            side_effect=OSError("test failure"),
        ):
            with self.assertRaises(RestoreJournalError):
                change_journal_state(self.root, "APPLYING")

        self.assertEqual(
            read_journal(self.root)["state"],
            "PREPARED",
        )

    def test_temporary_files_removed(self):
        create_journal(self.root, self.journal)

        change_journal_state(self.root, "APPLYING")

        self.assertEqual(
            list(self.root.iterdir()),
            [self.path],
        )


if __name__ == "__main__":
    unittest.main()
