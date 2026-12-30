"""Archive policy tests. Header fixtures are not executable or platform test results."""
import hashlib
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

from tools.delivery import MAC_ARM, ROOT, TARGETS, VERSION, assemble, executable, filename, package, verify_archive


def header(target):
    arm = target.startswith("aarch64")
    if target.endswith("-msvc"):
        return b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0" + (
            b"\x64\xaa" if arm else b"\x64\x86")
    if target.endswith("-musl"):
        return b"\x7fELF\x02\x01" + bytes(12) + (b"\xb7\0" if arm else b"\x3e\0")
    return b"\xcf\xfa\xed\xfe" + (b"\x0c" if arm else b"\x07") + b"\0\0\x01"


class Delivery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.incoming = self.root / "incoming"

    def create(self, target, data=None):
        binary = self.root / executable(target)
        binary.write_bytes(header(target) if data is None else data)
        return package(target, binary, self.incoming / f"candidate-{target}", smoke=False)

    def test_ijctl_archive_names_and_executables(self):
        for target in TARGETS:
            windows = target.endswith("-msvc")
            suffix = ".zip" if windows else ".tar.gz"
            self.assertEqual(filename(target), f"ijctl-{VERSION}-{target}{suffix}")
            self.assertEqual(executable(target), "ijctl.exe" if windows else "ijctl")

    def test_standalone_requires_pinned_daemon(self):
        from tools.daemon import locked, verify
        self.assertGreater(locked()["size"], 0)
        with self.assertRaisesRegex(ValueError, "Missing embedded daemon"):
            self.create(MAC_ARM)
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify(b"not a daemon")

    @patch("tools.daemon.verify_embedded")
    def test_complete_and_consistent_set(self, verify_jar):
        paths = [self.create(t) for t in TARGETS]
        dest = self.root / "delivery"
        assemble(self.incoming, dest, "a" * 40)
        self.assertTrue(verify_jar.called)
        self.assertEqual((dest / "REVISION").read_text(), f"ijctl {VERSION}\n{'a' * 40}\n")
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            self.assertEqual((dest / name).read_bytes(), (ROOT / name).read_bytes())
        self.assertEqual({p.name for p in paths}, {filename(t) for t in TARGETS})
        self.assertEqual((dest / "SHA256SUMS").read_text().splitlines(), sorted(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in paths))

    def test_incomplete_matrix_never_emits_a_delivery(self):
        self.create(TARGETS[1])
        dest = self.root / "delivery"
        with self.assertRaisesRegex(ValueError, "six archives"):
            assemble(self.incoming, dest, "b" * 40)
        self.assertFalse(dest.exists())

    def test_rejects_wrong_architecture_and_local_paths(self):
        with self.assertRaisesRegex(ValueError, "architecture"):
            self.create(MAC_ARM, header("x86_64-apple-darwin"))
        with self.assertRaisesRegex(ValueError, "machine path"):
            self.create(TARGETS[1], header(TARGETS[1]) + str(Path.home()).encode())

    def test_rejects_extra_files_even_in_an_expected_archive(self):
        target = "x86_64-pc-windows-msvc"
        path = self.create(target)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr(".work/launch.json", "{}")
        with self.assertRaisesRegex(ValueError, "archive member"):
            verify_archive(path, target)
