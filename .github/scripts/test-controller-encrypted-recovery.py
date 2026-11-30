import hashlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "controller_encrypted_recovery_tests", Path(__file__).with_name("controller-encrypted-recovery.py"))
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class RecoveryStreamGuards(unittest.TestCase):
    def test_stream_comparison_consumes_bytes_without_plaintext_extraction(self):
        data = b"isolated non-secret snapshot fixture\n" * 100000
        self.assertEqual(r.stream_digest(io.BytesIO(data)), hashlib.sha256(data).hexdigest())

    def test_off_node_plaintext_copy_is_rejected_before_opening_files(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            source, destination = Path(directory) / "snapshot.db", Path(directory) / "snapshot.gpg"
            source.write_bytes(b"isolated fixture")
            with self.assertRaisesRegex(RuntimeError, "Only verified ciphertext"):
                r.copy_cipher(source, destination, "unused")
            self.assertFalse(destination.exists())


@unittest.skipUnless(os.name == "posix" and os.geteuid() == 0, "Genuine isolated Linux-root file safeguards")
class NativeCipherCopyGuards(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="controller-cipher-isolated-", dir=Path.cwd())
        self.root = Path(self.directory.name)
        self.source = self.root / "source.gpg"
        self.destination = self.root / "destination.gpg"
        self.source.write_bytes(b"isolated ciphertext-copy protocol fixture")
        self.source.chmod(0o600)
        self.sha = r.digest(self.source)

    def tearDown(self):
        self.directory.cleanup()

    def test_private_cipher_copy_verifies_both_ends(self):
        copied = r.copy_cipher(self.source, self.destination, self.sha)
        self.assertEqual(r.digest(self.destination), self.sha)
        r.protected(self.destination, 0o600)
        self.assertTrue(r.same_inode(copied["source"], self.source.lstat()))
        self.assertTrue(r.same_inode(copied["destination"], self.destination.lstat()))

    def test_existing_identical_destination_is_not_overwritten(self):
        self.destination.write_bytes(self.source.read_bytes())
        self.destination.chmod(0o600)
        inode = self.destination.lstat().st_ino
        with self.assertRaises(FileExistsError):
            r.copy_cipher(self.source, self.destination, self.sha)
        self.assertEqual(self.destination.lstat().st_ino, inode)

    def test_unverified_source_and_symlink_never_go_off_node(self):
        with self.assertRaisesRegex(RuntimeError, "changed before copying"):
            r.copy_cipher(self.source, self.destination, "0" * 64)
        self.assertFalse(self.destination.exists())
        link = self.root / "link.gpg"
        link.symlink_to(self.source)
        with self.assertRaisesRegex(RuntimeError, "Protected recovery"):
            r.copy_cipher(link, self.destination, self.sha)
        self.assertFalse(self.destination.exists())

    def test_source_change_during_copy_is_explicitly_unaccepted(self):
        copy = r.shutil.copyfileobj

        def changed(*args):
            copy(*args)
            self.source.write_bytes(b"changed isolated fixture")

        with patch.object(r.shutil, "copyfileobj", side_effect=changed):
            with self.assertRaisesRegex(RuntimeError, "Off-node ciphertext verification"):
                r.copy_cipher(self.source, self.destination, self.sha)

    def test_identical_foreign_destination_inode_is_never_adopted(self):
        copy = r.shutil.copyfileobj
        replacement = self.root / "replacement.gpg"
        replacement.write_bytes(self.source.read_bytes())
        replacement.chmod(0o600)
        foreign_inode = replacement.lstat().st_ino

        def replaced(*args):
            copy(*args)
            os.replace(replacement, self.destination)

        with patch.object(r.shutil, "copyfileobj", side_effect=replaced):
            with self.assertRaisesRegex(RuntimeError, "Foreign ciphertext destination inode"):
                r.copy_cipher(self.source, self.destination, self.sha)
        self.assertEqual(self.destination.lstat().st_ino, foreign_inode)

    def test_source_inode_replacement_during_copy_is_never_adopted(self):
        copy = r.shutil.copyfileobj
        replacement = self.root / "replacement.gpg"
        replacement.write_bytes(self.source.read_bytes())
        replacement.chmod(0o600)

        def replaced(*args):
            copy(*args)
            os.replace(replacement, self.source)

        with patch.object(r.shutil, "copyfileobj", side_effect=replaced):
            with self.assertRaisesRegex(RuntimeError, "Verified ciphertext inode changed"):
                r.copy_cipher(self.source, self.destination, self.sha)

    def test_symlinked_destination_directory_is_rejected(self):
        link = self.root / "linked-destination"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "Private ciphertext destination"):
            r.copy_cipher(self.source, link / "destination.gpg", self.sha)
        self.assertFalse(self.destination.exists())

    def test_verified_module_executes_bound_bytes_without_reopening_replaced_code(self):
        source = self.root / "isolated-helper.py"
        source.write_bytes(b"value = 'verified original fixture'\n")
        source.chmod(0o444)
        expected = r.digest(source)
        replacement = self.root / "foreign-helper.py"
        replacement.write_bytes(b"value = 'foreign fixture'\n")
        replacement.chmod(0o444)
        read = r.protected_bytes

        def replace_after_verified_read(path):
            data = read(path)
            os.replace(replacement, source)
            return data

        with patch.object(r, "protected_bytes", side_effect=replace_after_verified_read):
            helper = r.module(source, expected, "isolated_descriptor_bound_fixture")
        self.assertEqual(helper.value, "verified original fixture")

    def test_same_content_source_rewrite_cannot_reuse_old_copy_metadata(self):
        copy = r.shutil.copyfileobj

        def rewrite(*args):
            copy(*args)
            self.source.write_bytes(self.source.read_bytes())

        with patch.object(r.shutil, "copyfileobj", side_effect=rewrite):
            with self.assertRaisesRegex(RuntimeError, "copy metadata changed"):
                r.copy_cipher(self.source, self.destination, self.sha)


if __name__ == "__main__":
    unittest.main()
