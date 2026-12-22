import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import helper  # noqa: F401  (puts generator/ on the path)
import check_signature as C

OPENSSL = shutil.which("openssl") or str(Path(os.environ.get("ProgramFiles", "/usr")) / "Git" / "usr" / "bin" / "openssl.exe")
NUMBER = b"keynum08"


class Signature(unittest.TestCase):
    """A key made for this test, and files as usign writes them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.manifest, self.sig, self.key = self.dir / "manifest.json", self.dir / "manifest.json.sig", self.dir / "lists.pub"
        self.manifest.write_bytes(b'{"format": 1}\n')
        self.make_key(self.dir / "one.pem", self.key, NUMBER)
        self.sign(self.dir / "one.pem", NUMBER)

    def openssl(self, *args):
        return subprocess.run([OPENSSL, *map(str, args)], check=True, capture_output=True, stdin=subprocess.DEVNULL).stdout

    def write(self, path, number, data):
        path.write_text("untrusted comment: made for a test\n" + base64.b64encode(b"Ed" + number + data).decode() + "\n", encoding="ascii", newline="\n")

    def make_key(self, pem, pub, number):
        self.openssl("genpkey", "-algorithm", "ed25519", "-out", pem)
        self.write(pub, number, self.openssl("pkey", "-in", pem, "-pubout", "-outform", "DER")[-32:])

    def sign(self, pem, number):
        raw = self.dir / "raw"
        self.openssl("pkeyutl", "-sign", "-inkey", pem, "-rawin", "-in", self.manifest, "-out", raw)
        self.write(self.sig, number, raw.read_bytes())

    def problem(self):
        return C.problem(self.manifest, self.sig, self.key, OPENSSL)

    def test_a_right_signature(self):
        self.assertIsNone(self.problem())

    def test_the_manifest_was_changed_after_it_was_signed(self):
        self.manifest.write_bytes(b'{"format": 2}\n')
        self.assertIn("does not fit", self.problem())

    def test_a_signature_made_with_another_key(self):
        self.make_key(self.dir / "two.pem", self.dir / "two.pub", b"keynum09")
        self.sign(self.dir / "two.pem", b"keynum09")
        self.assertIn("another key", self.problem())
        self.sign(self.dir / "two.pem", NUMBER)                    # it only says that it is ours
        self.assertIn("does not fit", self.problem())

    def test_no_signature_or_something_else_in_its_place(self):
        for text in ("", "hello\n", "untrusted comment: x\nnot base64!\n", "untrusted comment: x\nAAAA\n"):
            self.sig.write_text(text, encoding="ascii")
            self.assertIn("not a file of usign", self.problem())
        self.sig.unlink()
        self.assertIsNotNone(self.problem())

    def test_without_the_program_nothing_counts_as_signed(self):
        self.assertIsNotNone(C.problem(self.manifest, self.sig, self.key, str(self.dir / "no-openssl")))


if __name__ == "__main__":
    unittest.main()
