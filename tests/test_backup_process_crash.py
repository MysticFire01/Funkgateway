"""Real subprocess termination tests for restore recovery."""

import os
import signal
import stat
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path

from funkgateway.backup_journal import read_journal
from funkgateway.backup_recovery import recover_configuration
from funkgateway.config_lock import ConfigLock


CHILD = """
import os
import signal
import sys

from pathlib import Path

import funkgateway.backup_transaction as transaction
import funkgateway.backup_recovery as recovery

from funkgateway.config_lock import ConfigLock

root = Path(sys.argv[1])
scenario = sys.argv[2]

assert root.name == "crash-test-config"
assert (root / ".artificial-test-only").is_file()

files = {
    "config.json": b'{"state": "new"}',
    "profiles/Existing.json": b'{"profile": "new"}',
    "profiles/Added.json": b'{"added": true}',
    "rufzeichen.wav": b"artificial-audio",
}

def crash():
    os.kill(os.getpid(), signal.SIGKILL)

original_create = transaction.create_journal
original_change = transaction.change_journal_state
original_replace = transaction._atomic_replace
original_recovery_replace = recovery._atomic_replace
original_sync = transaction._sync_directory

counter = 0
commit_seen = False

def create(target, journal):
    if scenario == "before_prepared":
        crash()

    result = original_create(target, journal)

    if scenario == "after_prepared":
        crash()

    return result

def change(target, state):
    global commit_seen

    result = original_change(target, state)

    if state == "APPLYING" and scenario == "after_applying":
        crash()

    if state == "COMMITTED":
        commit_seen = True

        if scenario == "after_committed":
            crash()

    return result

def replace(path, data):
    global counter

    result = original_replace(path, data)

    counter += 1

    if scenario == "first_replacement" and counter == 1:
        crash()

    if scenario == "all_replacements" and counter == len(files):
        crash()

    return result

def recovery_replace(path, data):
    result = original_recovery_replace(path, data)

    if scenario == "during_recovery":
        crash()

    return result

def sync(directory):
    result = original_sync(directory)

    if (
        scenario == "after_journal_removal"
        and commit_seen
        and Path(directory) == root
        and not (root / ".fgrestore-journal.json").exists()
    ):
        crash()

    return result

transaction.create_journal = create
transaction.change_journal_state = change
transaction._atomic_replace = replace
transaction._sync_directory = sync

recovery._atomic_replace = recovery_replace

with ConfigLock(root) as lock:
    if scenario == "during_recovery":
        recovery.recover_locked_configuration(root, lock)
    else:
        transaction.restore_transaction(
            files,
            root,
            confirmed=True,
        )

raise AssertionError("Expected crash was not reached")
"""


class BackupProcessCrashTests(unittest.TestCase):

    OLD_CONFIG = b'{"state": "old"}'
    NEW_CONFIG = b'{"state": "new"}'

    OLD_PROFILE = b'{"profile": "old"}'
    NEW_PROFILE = b'{"profile": "new"}'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="fg-crash-test-"
        )

        self.addCleanup(self.temp.cleanup)

        self.root = (
            Path(self.temp.name)
            / "crash-test-config"
        )

        self.root.mkdir(mode=0o700)

        (self.root / ".artificial-test-only").touch()

        self.config = self.root / "config.json"
        self.config.write_bytes(self.OLD_CONFIG)
        self.config.chmod(0o600)

        self.profiles = self.root / "profiles"
        self.profiles.mkdir(mode=0o700)

        self.existing = self.profiles / "Existing.json"
        self.existing.write_bytes(self.OLD_PROFILE)
        self.existing.chmod(0o600)

        self.added = self.profiles / "Added.json"
        self.audio = self.root / "rufzeichen.wav"

        self.unrelated = self.profiles / "Unrelated.json"
        self.unrelated.write_bytes(b'{"keep": true}')

    def crash(self, scenario):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                CHILD,
                str(self.root),
                scenario,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        self.assertEqual(
            result.returncode,
            -signal.SIGKILL,
            msg=result.stdout + result.stderr,
        )

    def assert_old_configuration(self):
        self.assertEqual(
            self.config.read_bytes(),
            self.OLD_CONFIG,
        )

        self.assertEqual(
            self.existing.read_bytes(),
            self.OLD_PROFILE,
        )

        self.assertFalse(self.added.exists())
        self.assertFalse(self.audio.exists())

        self.assertEqual(
            self.unrelated.read_bytes(),
            b'{"keep": true}',
        )

    def assert_new_configuration(self):
        self.assertEqual(
            self.config.read_bytes(),
            self.NEW_CONFIG,
        )

        self.assertEqual(
            self.existing.read_bytes(),
            self.NEW_PROFILE,
        )

        self.assertEqual(
            self.added.read_bytes(),
            b'{"added": true}',
        )

        self.assertEqual(
            self.audio.read_bytes(),
            b"artificial-audio",
        )

        self.assertEqual(
            self.unrelated.read_bytes(),
            b'{"keep": true}',
        )

    def recover(self):
        result = recover_configuration(self.root)

        self.assertIsNone(read_journal(self.root))

        return result

    def test_crash_before_journal_publication(self):
        self.crash("before_prepared")

        self.assertIsNone(read_journal(self.root))

        result = self.recover()

        self.assertEqual(result["status"], "clean")
        self.assert_old_configuration()

    def test_crash_after_prepared(self):
        self.crash("after_prepared")

        self.assertEqual(
            read_journal(self.root)["state"],
            "PREPARED",
        )

        result = self.recover()

        self.assertEqual(result["status"], "rolled_back")
        self.assert_old_configuration()

    def test_crash_after_applying(self):
        self.crash("after_applying")

        self.assertEqual(
            read_journal(self.root)["state"],
            "APPLYING",
        )

        result = self.recover()

        self.assertEqual(result["status"], "rolled_back")
        self.assert_old_configuration()

    def test_crash_after_first_file_replacement(self):
        self.crash("first_replacement")

        self.assertTrue(self.added.exists())

        self.assertEqual(
            self.config.read_bytes(),
            self.OLD_CONFIG,
        )

        result = self.recover()

        self.assertEqual(result["status"], "rolled_back")
        self.assert_old_configuration()

    def test_crash_after_all_file_replacements(self):
        self.crash("all_replacements")

        self.assert_new_configuration()

        result = self.recover()

        self.assertEqual(result["status"], "rolled_back")
        self.assert_old_configuration()

    def test_crash_after_committed(self):
        self.crash("after_committed")

        self.assertEqual(
            read_journal(self.root)["state"],
            "COMMITTED",
        )

        result = self.recover()

        self.assertEqual(result["status"], "committed")
        self.assert_new_configuration()

    def test_crash_during_recovery(self):
        self.crash("all_replacements")

        self.crash("during_recovery")

        self.assertEqual(
            read_journal(self.root)["state"],
            "ROLLING_BACK",
        )

        result = self.recover()

        self.assertEqual(result["status"], "rolled_back")
        self.assert_old_configuration()

    def test_crash_after_journal_removal(self):
        self.crash("after_journal_removal")

        result = self.recover()

        self.assertEqual(result["status"], "clean")
        self.assert_new_configuration()

    def test_process_lock_released_after_sigkill(self):
        self.crash("after_applying")

        with ConfigLock(self.root) as lock:
            self.assertTrue(lock.acquired)

        self.recover()
        self.assert_old_configuration()

    def test_private_permissions_after_crash_recovery(self):
        self.crash("all_replacements")

        self.recover()

        for path in (self.config, self.existing):
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode),
                0o600,
            )

    def test_repeated_recovery_is_clean(self):
        self.crash("first_replacement")

        first = self.recover()
        second = self.recover()

        self.assertEqual(first["status"], "rolled_back")
        self.assertEqual(second["status"], "clean")

        self.assert_old_configuration()

    def test_snapshot_retained_after_process_crash(self):
        self.crash("all_replacements")

        result = self.recover()

        snapshot = result["rollback_directory"]

        self.assertEqual(
            (snapshot / "config.json").read_bytes(),
            self.OLD_CONFIG,
        )

        self.assertEqual(
            (snapshot / "profiles/Existing.json").read_bytes(),
            self.OLD_PROFILE,
        )


if __name__ == "__main__":
    unittest.main()
