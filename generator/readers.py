"""The formats of the sources: bytes of one downloaded file -> (values, refused values). Python 3 standard library only.

A downloaded file is data: it is only read, never run, and an archive is read in memory, nothing of it is written to the disk.
"""

import csv
import io
import ipaddress
import json
import re
import tarfile

BOM = bytes((0xEF, 0xBB, 0xBF))
HTML_START = re.compile(rb"\s*(<!doctype|<html|<head|<body|<\?xml)", re.I)
MAX_REFUSED_SHARE = 4                       # more than 1/4 of the lines refused: the file is not the list we expect
MAX_UNPACKED = 64 * 1024 * 1024             # an archive that unpacks to more is not the one we expect
NAME_KINDS = ("names", "v2fly", "v2fly-tree")
NET_KINDS = ("cidr4", "cidr6", "cidr", "aws", "csv")


class SourceProblem(Exception):
    """A source file that cannot be used; ``args[0]`` is a short stable reason."""


def is_domain(name):
    if len(name) > 253 or not re.fullmatch(r"[a-z0-9-]+([.][a-z0-9-]+)+", name):
        return False
    labels = name.split(".")
    return all(len(p) <= 63 and not p.startswith("-") and not p.endswith("-") for p in labels) and not labels[-1].isdigit()


def text_of_body(data):
    if b"\x00" in data or HTML_START.match(data[:512].removeprefix(BOM)):
        raise SourceProblem("bad-format")
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise SourceProblem("bad-format")


def read_lines(text):
    """The names of a list file: ``#`` comments off, lower case, a leading ``*.``/``.`` and a trailing dot off (as the router's lists)."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.split("#", 1)[0].strip().lower().lstrip("*.").rstrip(".")
        if line:
            out.append(line)
    return out


def network(value, version=None):
    try:
        net = ipaddress.ip_network(value, strict=False)
    except ValueError:
        return None
    return net if version is None or net.version == version else None


# ------------------------------------------------------------------------------------------------------------------------ archives
def unpack(data, folder):
    """A ``.tar.gz`` of a repository -> {path below the top folder: bytes} of the files in ``folder`` and of the ones beside it."""
    files, total = {}, 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                total += member.size
                if total > MAX_UNPACKED:
                    raise SourceProblem("too-big")
                rel = member.name.split("/", 1)[-1]
                if rel.startswith(folder + "/") or "/" not in rel:
                    files[rel] = tar.extractfile(member).read()
    except (tarfile.TarError, OSError, EOFError):
        raise SourceProblem("bad-format")
    if not any(rel.startswith(folder + "/") for rel in files):
        raise SourceProblem("empty")
    return files


# --------------------------------------------------------------------------------------------------------------------------- v2fly
def v2fly_rules(text):
    """The rules of one file of domain-list-community -> ([(name, attributes)], [(included file, wanted, unwanted attributes)]).

    ``regexp:`` and ``keyword:`` rules are left out: a router takes names only."""
    rules, includes = [], []
    for line in text.split("\n"):
        words = line.split("#", 1)[0].split()
        if not words:
            continue
        rule, marks = words[0].lower(), [w[1:].lower() for w in words[1:] if w.startswith("@")]
        kind, _, value = rule.rpartition(":")
        if kind == "include":
            includes.append((value, {m for m in marks if not m.startswith("-")}, {m[1:] for m in marks if m.startswith("-")}))
        elif kind in ("", "domain", "full"):
            rules.append((value.rstrip("."), set(marks)))
    return rules, includes


# a list of a service has no use for its advertising and telemetry names and for its Chinese branch
V2FLY_SKIP = {"ads", "telemetry", "cn"}


def read_v2fly(files, folder, name):
    """One file, without the lists it includes: each of them is another service, a list that wants one names it itself."""
    data = files.get(f"{folder}/{name}")
    if data is None:
        raise SourceProblem("no-such-list")
    rules, _ = v2fly_rules(text_of_body(data))
    names = [n for n, marks in rules if not marks & V2FLY_SKIP and "." in n]         # «youtube» alone is a whole zone
    return [n for n in names if is_domain(n)], [n for n in names if not is_domain(n)]


def read_v2fly_tree(files, folder, name):
    """One file with everything it includes, advertising too: for the guard, which must know every name of a kind."""
    out, seen = [], set()

    def walk(item, wanted, unwanted):
        data = files.get(f"{folder}/{item}")
        if data is None or (item, frozenset(wanted), frozenset(unwanted)) in seen:
            return
        seen.add((item, frozenset(wanted), frozenset(unwanted)))
        rules, includes = v2fly_rules(text_of_body(data))
        out.extend(n for n, marks in rules if wanted <= marks and not unwanted & marks and is_domain(n))
        for child, more, less in includes:
            walk(child, wanted | more, unwanted | less)

    if f"{folder}/{name}" not in files:
        raise SourceProblem("no-such-list")
    walk(name, set(), set())
    return sorted(set(out)), []


# ------------------------------------------------------------------------------------------------------------------ one downloaded file
def read_aws(data, pick):
    """``ip-ranges.json`` of Amazon: the ranges of one of its services (``pick``)."""
    try:
        d = json.loads(text_of_body(data))
        out = [p["ip_prefix"] for p in d["prefixes"] if p["service"] == pick]
        return out + [p["ipv6_prefix"] for p in d["ipv6_prefixes"] if p["service"] == pick]
    except (ValueError, KeyError, TypeError):
        raise SourceProblem("bad-format")


def parse_input(data, as_kind, pick=None):
    """Bytes of one source file -> (valid values, refused values); ``SourceProblem`` when the file is not the list we expect."""
    if as_kind == "aws":
        lines = read_aws(data, pick)
    elif as_kind == "csv":
        lines = [row[0].strip() for row in csv.reader(io.StringIO(text_of_body(data))) if row and row[0].strip()]
    else:
        lines = read_lines(text_of_body(data))
    if not lines:
        raise SourceProblem("empty")
    version = {"cidr4": 4, "cidr6": 6}.get(as_kind)
    valid, refused = [], []
    for line in lines:
        ok = is_domain(line) if as_kind == "names" else network(line, version) is not None
        (valid if ok else refused).append(line)
    if not valid or len(refused) * MAX_REFUSED_SHARE > len(lines):
        raise SourceProblem("bad-format")
    return valid, refused
