#!/usr/bin/env python3
"""Is ``lists/manifest.json`` signed with our key? Python 3 standard library and the ``openssl`` program.

The signature is made by ``usign`` (OpenWrt) in the one step that holds the secret key; this check needs only the open key, so every other
step can make it: the build to see whether anything has to be signed, the publication before a file leaves the repository.

``usign`` writes plain Ed25519: the second line of the files is base64 of ``Ed``, the 8 bytes of the key number and the key (32 bytes) or
the signature (64 bytes).

    python3 generator/check_signature.py [--lists lists] [--key keys/lists.pub]

Exit codes: 0 signed with this key, 1 no signature or not a right one.
"""

import argparse
import base64
import binascii
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
KEY_HEAD = bytes.fromhex("302a300506032b6570032100")         # an Ed25519 key in DER: this and the 32 bytes


def second_line(path, size):
    """-> (the key number, the bytes after it) of a file of ``usign``, or ValueError."""
    lines = path.read_text(encoding="ascii").splitlines()
    if len(lines) != 2 or not lines[0].startswith("untrusted comment:"):
        raise ValueError(f"{path.name}: not a file of usign")
    try:
        raw = base64.b64decode(lines[1], validate=True)
    except binascii.Error:
        raise ValueError(f"{path.name}: not a file of usign")
    if len(raw) != 10 + size or raw[:2] != b"Ed":
        raise ValueError(f"{path.name}: not a file of usign")
    return raw[2:10], raw[10:]


def problem(manifest, signature, key, openssl="openssl"):
    """Why the manifest is not signed with ``key``, or None when it is."""
    try:
        number, public = second_line(key, 32)
        signed_by, sig = second_line(signature, 64)
        if signed_by != number:
            return "signed with another key"
        with tempfile.TemporaryDirectory() as tmp:
            pub, raw = Path(tmp) / "key.der", Path(tmp) / "sig.bin"
            pub.write_bytes(KEY_HEAD + public)
            raw.write_bytes(sig)
            done = subprocess.run([openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(pub), "-keyform", "DER", "-rawin", "-in", str(manifest),
                                   "-sigfile", str(raw)], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"{type(e).__name__}: {e}" if not isinstance(e, ValueError) else str(e)
    return None if done.returncode == 0 else "the signature does not fit the manifest"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lists", default=str(ROOT / "lists"))
    ap.add_argument("--key", default=str(ROOT / "keys" / "lists.pub"))
    ap.add_argument("--openssl", default="openssl")
    args = ap.parse_args(argv)
    lists = Path(args.lists)
    wrong = problem(lists / "manifest.json", lists / "manifest.json.sig", Path(args.key), args.openssl)
    print("NOT SIGNED: " + wrong if wrong else "OK: the manifest is signed with keys/lists.pub")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
