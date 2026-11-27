import tempfile
import unittest
from pathlib import Path

from megatron_xmr2.wownero_wallet import PendingWallet, recovery_words, target_path


class WowneroWalletTest(unittest.TestCase):
    def test_native_recovery_output_contract(self):
        rows = ["alpha " * 8, "bravo " * 8, "charlie " * 9]
        console = "\n".join(["NOTE: the following 25 words can be used to recover access", "", *rows])
        self.assertEqual(len(recovery_words(console).split()), 25)
        with self.assertRaises(RuntimeError):
            recovery_words("No phrase received")

    def test_backup_commit_never_overwrites_wallet_or_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            target = target_path(folder, "example.wow")
            staging = tempfile.TemporaryDirectory(dir=folder)
            staged = Path(staging.name) / target.name
            staged.write_text("new-cache")
            staged.with_name(staged.name + ".keys").write_text("new-keys")
            pending = PendingWallet(target, staging, "fixture")
            try:
                target.write_text("existing")
                with self.assertRaises(FileExistsError):
                    pending.commit()
                self.assertEqual(target.read_text(), "existing")
                target.unlink()
                pending.commit()
                self.assertEqual(target.read_text(), "new-cache")
                self.assertEqual(target.with_name(target.name + ".keys").read_text(), "new-keys")
            finally:
                pending.close()

    def test_cancellation_leaves_destination_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            target = target_path(folder, "cancelled")
            staging = tempfile.TemporaryDirectory(dir=folder)
            (Path(staging.name) / target.name).write_text("temporary")
            pending = PendingWallet(target, staging, "fixture")
            pending.close()
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual(pending.phrase, "")
