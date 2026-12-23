#!/usr/bin/env python3
"""Check before a commit: nothing in this repository may look like a secret, a client's data or the address of a server.

Python 3 standard library only; independent of the builder on purpose (a bug there must not weaken this check).

    python3 generator/scan_publish.py [--root .] [--lists lists] [--status status] [--deny-env NAME]

* ``lists/*.domains``: every line is a plain domain name, none under a reserved suffix (``.lan``, ``.local``, ``.arpa``...); ``lists/*.subnets4|6``: every line is a network of the right family,
  written without host bits, public (no private, loopback, link-local, CGNAT or reserved range) and not wider than /8 (IPv4) or /16 (IPv6);
  nothing else but ``manifest.json`` and its signature ``manifest.json.sig`` (the two lines usign writes) is in ``lists/``; no list and
  not all of them together are over 2 MB (a router refuses more);
* ``lists/manifest.json``: the format version, and sha256 / lines / bytes of every file are what the files really are;
* ``status/sources/<source>/<file>.txt`` (the last good copies of the sources): the line with the time, then names or networks and nothing else;
  beside them only ``status/last_check.json``, with the fields it has and no others;
* every text file of the repository: no private key block, no proxy link (vless://, vmess://, trojan://, ss://, hysteria2://, tuic://, wireguard://),
  no ``user:password@`` address, no UUID, MAC address, ``password=``/``token=``-like assignment, known access-token shape, and no bare IP
  address (a network written with its prefix is fine);
* with ``--deny-env NAME`` (for a run on the project's own machine; the workflow does not use it, the addresses of our nodes never go to GitHub,
  not even as a secret): the environment variable NAME holds the addresses and names of our own nodes (one per line or separated by commas):
  none of them may appear anywhere, and no list line may be one of them or lie inside one of them (a wider public range that merely contains
  a node is fine). The values are never printed.

The patterns follow ``tools/check_docs.py`` (SECRET) and ``src/urbx_ref/guards.py`` (KEY_BLOCK, UUID, MAC) of the application repository.
Findings are printed as ``file:line: rule`` (never the matched text); exit code 0 clean, 1 findings.
"""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sys

LIST_FILE = re.compile(r"[a-z][a-z0-9_]{0,47}\.(domains|subnets4|subnets6)\Z")
TEXT_SUFFIX = {".md", ".json", ".tsv", ".py", ".yml", ".yaml", ".txt", ".gitattributes", "", ".key", ".sec", ".pub", ".sig"}
# manifest.json.sig as usign writes it: the comment line and 74 bytes in base64
SIGNATURE = re.compile(rb"untrusted comment: [^\r\n]{0,200}\n[A-Za-z0-9+/]{99}=\n")
SKIP_DIRS = {".git", "__pycache__", "node_modules", "_tmp"}
TAKEN = re.compile(r"# taken \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")
COPY_FILE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}/[A-Za-z0-9._-]{1,200}\.txt\Z")
CHECK_FIELDS = {"format", "checked_at", "lists_version", "builds", "files", "sources", "problems"}
MAX_TEXT = 8 * 1024 * 1024
MAX_LIST_BYTES = 2 * 1024 * 1024    # one list, and all of them together: more a router refuses
MIN_PREFIX = {4: 8, 6: 16}
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]

PATTERNS = (
    ("key-block", re.compile("-" * 5 + "BEGIN")),            # not written out: this file is scanned too
    ("signing-secret-key", re.compile(r"RWRCSw[A-Za-z0-9+/]{100,}")),                         # the secret half of a usign key
    ("proxy-link", re.compile(r"(?i)\b(?:vless|vmess|trojan|ssr?|hysteria2?|hy2|tuic|wireguard|socks5h?)://\S{6,}")),
    ("credentials-in-url", re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")),
    ("uuid", re.compile(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b")),
    ("mac", re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")),
    ("secret-assignment", re.compile(r"(?i)\b(?:password|passwd|private[_-]?key|secret|token|api[_-]?key|psk|pbk)\b\s*[:=]\s*[\"']?[^\s\"'`;,]{8,}")),
    ("access-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bAKIA[0-9A-Z]{16}\b|\bxox[baprs]-[A-Za-z0-9-]{10,}|"
                               r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
)
MAC_ONLY = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
BARE_V4 = re.compile(r"(?<![\w.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![\w.]|/\d)")
BARE_V6 = re.compile(r"(?<![\w:])((?:[0-9A-Fa-f]{1,4}:){4,7}[0-9A-Fa-f]{1,4})(?![\w:]|/\d)")


def is_domain(name):
    if len(name) > 253 or not re.fullmatch(r"[a-z0-9-]+([.][a-z0-9-]+)+", name):
        return False
    labels = name.split(".")
    return all(len(p) <= 63 and not p.startswith("-") and not p.endswith("-") for p in labels) and not labels[-1].isdigit()


RESERVED_SUFFIXES = ("arpa", "lan", "local", "home", "internal", "localdomain", "test", "invalid", "onion")


def covers(entry, host):
    return host == entry or host.endswith("." + entry)


class Denylist:
    def __init__(self, text):
        self.words, self.nets, self.domains = [], [], []
        for item in re.split(r"[\s,;]+", text or ""):
            item = item.strip().lower()
            if not item:
                continue
            self.words.append(item)
            try:
                self.nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                self.domains.append(item.lstrip("*.").rstrip("."))

    def hit_in_text(self, line):
        low = line.lower()
        return any(re.search(r"(?<![\w.-])" + re.escape(w) + r"(?![\w-])", low) for w in self.words)

    def hit_domain(self, name):
        return any(covers(d, name) for d in self.domains)

    def hit_net(self, net):
        return any(net.version == d.version and net.subnet_of(d) for d in self.nets)


def check_list_file(path, deny):
    found = []
    name = path.name
    suffix = name.rsplit(".", 1)[1]
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return [(name, 0, "not-utf8")]
    if "\r" in text:
        found.append((name, 0, "carriage-return"))
    if text and not text.endswith("\n"):
        found.append((name, 0, "no-final-newline"))
    for no, line in enumerate(text.split("\n"), 1):
        if not line and no == text.count("\n") + 1:
            continue
        if suffix == "domains":
            if not is_domain(line):
                found.append((name, no, "not-a-domain-name"))
            elif line.split(".")[-1] in RESERVED_SUFFIXES:
                found.append((name, no, "reserved-name"))
            elif deny.hit_domain(line):
                found.append((name, no, "denylist"))
            continue
        version = 6 if suffix == "subnets6" else 4
        try:
            net = ipaddress.ip_network(line, strict=True)
        except ValueError:
            found.append((name, no, "not-a-network"))
            continue
        if net.version != version:
            found.append((name, no, "wrong-family"))
        elif not net.is_global:
            found.append((name, no, "non-public-range"))
        elif net.prefixlen < MIN_PREFIX[version]:
            found.append((name, no, "range-too-wide"))
        elif deny.hit_net(net):
            found.append((name, no, "denylist"))
    return found


def count_lines(data):
    return sum(1 for line in data.decode("utf-8", "replace").split("\n") if line.strip())


def check_lists(folder, deny):
    found = []
    if not folder.is_dir():
        return [("lists", 0, "no-lists-folder")]
    actual = {}
    for f in sorted(folder.iterdir()):
        if f.name == "manifest.json":
            continue
        if f.name == "manifest.json.sig" and f.is_file():
            if not SIGNATURE.fullmatch(f.read_bytes()):
                found.append((f.name, 0, "bad-signature-file"))
            continue
        if not f.is_file() or not LIST_FILE.match(f.name):
            found.append((f.name, 0, "unexpected-file"))
            continue
        actual[f.name] = f.read_bytes()
        if len(actual[f.name]) > MAX_LIST_BYTES:
            found.append((f.name, 0, "list-too-big"))
        found += check_list_file(f, deny)
    if sum(len(data) for data in actual.values()) > MAX_LIST_BYTES:
        found.append(("lists", 0, "lists-too-big"))
    try:
        manifest = json.loads((folder / "manifest.json").read_bytes())
    except (OSError, ValueError):
        return found + [("manifest.json", 0, "unreadable-manifest")]
    if manifest.get("format") != 1 or not manifest.get("built_at") or manifest.get("version") != manifest.get("built_at"):
        found.append(("manifest.json", 0, "bad-header"))
    listed = manifest.get("files", {})
    for name in sorted(set(listed) | set(actual)):
        data, want = actual.get(name), listed.get(name)
        if data is None or want is None:
            found.append((name, 0, "manifest-and-folder-differ"))
        elif (want.get("sha256") != hashlib.sha256(data).hexdigest() or want.get("lines") != count_lines(data)
              or want.get("bytes") != len(data)):
            found.append((name, 0, "manifest-does-not-match-file"))
    for k in manifest.get("kept", []):
        if k.get("file") not in actual:
            found.append(("manifest.json", 0, "kept-file-is-missing"))
    return found


def check_copy(path, rel, deny):
    """A last good copy of a source: strangers wrote it, so every line must be a name or a network and nothing else."""
    try:
        lines = path.read_bytes().decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return [(rel, 0, "not-utf8")]
    found = [] if TAKEN.match(lines[0]) and lines[-1] == "" and len(lines) > 2 else [(rel, 0, "bad-copy-of-a-source")]
    for no, line in enumerate(lines[1:-1], 2):
        if is_domain(line) and not line.replace(".", "").isdigit():
            if deny.hit_domain(line):
                found.append((rel, no, "denylist"))
            continue
        try:
            net = ipaddress.ip_network(line, strict=True)
        except ValueError:
            found.append((rel, no, "not-a-name-or-network"))
            continue
        if "/" not in line:
            found.append((rel, no, "bare-ip-address"))
        elif deny.hit_net(net):
            found.append((rel, no, "denylist"))
    return found


def check_status(folder, deny):
    found = []
    for path in sorted(folder.rglob("*")) if folder.is_dir() else ():
        rel = path.relative_to(folder).as_posix()
        if path.is_dir():
            continue
        if rel == "last_check.json":
            try:
                fields = set(json.loads(path.read_bytes()))
            except (ValueError, TypeError):
                fields = None
            if fields != CHECK_FIELDS:
                found.append(("status/" + rel, 0, "bad-check-file"))
        elif rel.startswith("sources/") and COPY_FILE.match(rel.removeprefix("sources/")):
            found += check_copy(path, "status/" + rel, deny)
        else:
            found.append(("status/" + rel, 0, "unexpected-file"))
    return found


def iter_text_files(root):
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(dirpath) / name
            if path.suffix.lower() in TEXT_SUFFIX or name in (".gitattributes", ".gitignore"):
                yield path


def is_documentation(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in n for n in DOC_NETS if n.version == ip.version)


def check_text(root, lists_dir, deny, status_dir=None):
    found = []
    for path in iter_text_files(root):
        rel = path.relative_to(root).as_posix()
        in_lists = lists_dir in path.parents and path.name != "manifest.json" or status_dir in path.parents and path.name != "last_check.json"
        if in_lists or path.stat().st_size > MAX_TEXT:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            found.append((rel, 0, "unreadable-text"))
            continue
        for no, line in enumerate(text.split("\n"), 1):
            for rule, rx in PATTERNS:
                if rx.search(line):
                    found.append((rel, no, rule))
            for rx in (BARE_V4, BARE_V6):
                for m in rx.finditer(line):
                    if not is_documentation(m.group(1)) and not MAC_ONLY.fullmatch(m.group(1)):     # a MAC address has its own rule
                        found.append((rel, no, "bare-ip-address"))
            if deny.words and deny.hit_in_text(line):
                found.append((rel, no, "denylist"))
    return found


def scan(root, lists_dir, deny_text="", status_dir=None):
    deny, status_dir = Denylist(deny_text), status_dir or root / "status"
    return sorted(set(check_lists(lists_dir, deny) + check_status(status_dir, deny) + check_text(root, lists_dir, deny, status_dir)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--lists", default=None, help="folder of the built lists (default <root>/lists)")
    ap.add_argument("--status", default=None, help="folder of the last good copies (default <root>/status)")
    ap.add_argument("--deny-env", default=None, help="environment variable that holds our node addresses and names")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    lists_dir = Path(args.lists).resolve() if args.lists else root / "lists"
    deny_text = os.environ.get(args.deny_env, "") if args.deny_env else ""
    if args.deny_env and not deny_text.strip():
        print(f"note: {args.deny_env} is empty: only the general rules are applied")
    findings = scan(root, lists_dir, deny_text, Path(args.status).resolve() if args.status else None)
    for where, no, rule in findings:
        print(f"{where}:{no}: {rule}" if no else f"{where}: {rule}")
    print("FOUND %d problem(s): nothing is committed" % len(findings) if findings else "OK: no secret shapes, no bare addresses, lists are strict")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
