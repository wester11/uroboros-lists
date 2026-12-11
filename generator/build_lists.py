#!/usr/bin/env python3
"""UROBOROS lists builder: service lists (domains, IPv4/IPv6 subnets) from public sources and our own additions.

Python 3 standard library only. Reads the definitions in ``data/`` and writes ``lists/<id>.domains|subnets4|subnets6`` plus
``lists/manifest.json`` (build time UTC, format version, sha256 and line count of every file, what was kept from the last build).

Publication rule (no file is ever replaced by a worse one). A file keeps the previous build when
  * a source it is built from did not download, was empty, or is not a list (HTML, binary, mostly garbage);
  * the new file is empty;
  * the new file has less than half of the previous line count;
  * an address that must be covered (e.g. Telegram data centres) is not covered any more.
The reason goes to the log (GitHub annotations with ``--annotations``) and to ``kept`` in ``manifest.json``.
A file that cannot be built and has no previous build is *missing*: the run ends with exit code 4 and the workflow commits nothing.

    python3 generator/build_lists.py                       build into lists/ from the network
    python3 generator/build_lists.py --from-dir SNAPSHOT   offline: SNAPSHOT/<source id>/<path> instead of the network
    python3 generator/build_lists.py --probe-sources       download every source (also disabled ones) and report, write nothing

Exit codes: 0 ok (kept files are warnings), 2 definitions are wrong, 3 no source could be read (outage), 4 a file is missing.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import http.client
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

FORMAT_VERSION = 1
GENERATOR = "build_lists.py/1"
ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = "uroboros-lists-builder/1 (+https://github.com/wester11/uroboros-lists)"
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_REFUSED_SHARE = 4            # more than 1/4 of the lines refused: the file is not the list we expect
# what a router accepts (lib/lists.uc FILE_MAX, TOTAL_MAX): never publish what it would refuse
MAX_FILE_BYTES = MAX_TOTAL_BYTES = 2 * 1024 * 1024
FETCH_TRIES = (0, 2, 6)          # seconds to wait before each try
EXIT_OK, EXIT_CONFIG, EXIT_OUTAGE, EXIT_MISSING = 0, 2, 3, 4

LIST_ID = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
LIST_FILE = re.compile(r"[a-z][a-z0-9_]{0,47}\.(domains|subnets4|subnets6)\Z")
SOURCE_REF = re.compile(r"([a-z0-9][a-z0-9._-]{0,63})(?::([^\t\r\n]{1,200}))?\Z")
KINDS = ("domain", "subnet4", "subnet6", "carve4")
INPUT_AS = ("names", "cidr4", "cidr6", "cidr")
BOM = bytes((0xEF, 0xBB, 0xBF))
HTML_START = re.compile(rb"\s*(<!doctype|<html|<head|<body|<\?xml)", re.I)


class ConfigError(ValueError):
    pass


class SourceProblem(Exception):
    """A source file that cannot be used; ``args[0]`` is a short stable reason (it goes to manifest.json)."""


# ------------------------------------------------------------------------------------------------------------------ name and network rules
def is_domain(name):
    if len(name) > 253 or not re.fullmatch(r"[a-z0-9-]+([.][a-z0-9-]+)+", name):
        return False
    labels = name.split(".")
    return all(len(p) <= 63 and not p.startswith("-") and not p.endswith("-") for p in labels) and not labels[-1].isdigit()


# names that mean something only inside a house or are set aside; a router refuses them (lib/core/util.uc RESERVED_SUFFIXES)
RESERVED_SUFFIXES = ("arpa", "lan", "local", "home", "internal", "localdomain", "test", "invalid", "onion")


def is_reserved(name):
    return any(name == s or name.endswith("." + s) for s in RESERVED_SUFFIXES)


def covers(entry, host):
    return host == entry or host.endswith("." + entry)


def minimal(names):
    """Drop a name covered by another kept name (a ``domain`` rule covers its sub-names); sorted."""
    keep = []
    for n in sorted(set(names), key=lambda x: (x.count("."), x)):
        if not any(covers(k, n) for k in keep):
            keep.append(n)
    return sorted(keep)


def nets(values, version):
    out = []
    for v in values:
        try:
            net = ipaddress.ip_network(v, strict=False)
        except ValueError:
            continue
        if net.version == version:
            out.append(net)
    return [str(n) for n in ipaddress.collapse_addresses(out)]


def carve(networks, holes):
    """The IPv4 ``networks`` (strings) without the ranges ``holes``: a network that holds a hole is cut around it, one inside it goes."""
    out = [ipaddress.ip_network(n) for n in networks]
    for hole in (ipaddress.ip_network(h) for h in holes):
        rest = []
        for net in out:
            if not net.overlaps(hole):
                rest.append(net)
            elif hole.subnet_of(net) and net != hole:
                rest.extend(net.address_exclude(hole))
        out = rest
    return [str(n) for n in ipaddress.collapse_addresses(out)]


def read_lines(text):
    """The names of a list file: ``#`` comments off, lower case, a leading ``*.``/``.`` and a trailing dot off (as the router's lists)."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.split("#", 1)[0].strip().lower().lstrip("*.").rstrip(".")
        if line:
            out.append(line)
    return out


# ------------------------------------------------------------------------------------------------------------------------ definitions
class Config:
    def __init__(self, sources, lists, additions, own_sources):
        self.sources = sources            # {id: dict} the sources that are downloaded
        self.lists = lists                # {id: dict} the lists that have inputs from sources
        self.additions = additions        # {list id: {kind: [(value, source ref)]}}
        self.own_sources = own_sources    # {id: dict} where our own rows come from


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path.name}: {e}")


def parse_additions(text, own_sources):
    rows, seen = {}, set()
    for no, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) != 4:
            raise ConfigError(f"additions.tsv:{no}: 4 tab-separated columns expected (list, kind, value, source)")
        ident, kind, value, source = (c.strip() for c in cols)
        if not LIST_ID.match(ident):
            raise ConfigError(f"additions.tsv:{no}: bad list id {ident!r}")
        if kind not in KINDS:
            raise ConfigError(f"additions.tsv:{no}: unknown kind {kind!r}")
        ref = SOURCE_REF.match(source)
        if not ref or ref.group(1) not in own_sources:
            raise ConfigError(f"additions.tsv:{no}: the source {source!r} of {value!r} is not in data/sources.json (own)")
        if kind == "domain":
            if not is_domain(value):
                raise ConfigError(f"additions.tsv:{no}: not a domain name: {value!r}")
        else:
            try:
                net = ipaddress.ip_network(value, strict=True)
            except ValueError:
                raise ConfigError(f"additions.tsv:{no}: not a network: {value!r}")
            if net.version != (6 if kind == "subnet6" else 4):
                raise ConfigError(f"additions.tsv:{no}: {value!r} does not fit {kind}")
        key = (ident, kind, value)
        if key in seen:
            raise ConfigError(f"additions.tsv:{no}: the row {ident} {kind} {value} is repeated")
        seen.add(key)
        rows.setdefault(ident, {}).setdefault(kind, []).append((value, source))
    return rows


def load_config(root):
    data = root / "data"
    reg = read_json(data / "sources.json")
    sources = {}
    for s in reg.get("fetched", []):
        for key in ("id", "url", "license", "refresh"):
            if not s.get(key):
                raise ConfigError(f"sources.json: a source has no {key}: {s}")
        if not s["url"].startswith("https://"):
            raise ConfigError("sources.json: only https:// addresses: " + s["id"])
        if s["id"] in sources:
            raise ConfigError("sources.json: repeated source " + s["id"])
        sources[s["id"]] = s
    own_sources = reg.get("own", {})
    if not isinstance(own_sources, dict) or not own_sources:
        raise ConfigError("sources.json: 'own' must name where our own rows come from")
    for ident, info in own_sources.items():
        if not SOURCE_REF.match(ident) or ":" in ident or not info.get("title"):
            raise ConfigError("sources.json: bad own source " + ident)
    lists = {}
    for entry in read_json(data / "lists.json").get("lists", []):
        ident = entry.get("id", "")
        if not LIST_ID.match(ident) or ident in lists:
            raise ConfigError(f"lists.json: bad or repeated list id {ident!r}")
        if entry.get("kind") not in ("service", "community"):
            raise ConfigError(f"lists.json: {ident}: kind must be service or community")
        for group in ("names", "subnets"):
            for item in entry.get(group, []):
                if item.get("source") not in sources:
                    raise ConfigError(f"lists.json: {ident}: unknown source {item.get('source')!r}")
                if item.get("as") not in INPUT_AS or (group == "names") != (item.get("as") == "names"):
                    raise ConfigError(f"lists.json: {ident}: bad 'as' in {group}: {item.get('as')!r}")
                if not item.get("path"):
                    raise ConfigError(f"lists.json: {ident}: an input without path")
                for suffix in item.get("only") or []:
                    if not is_domain(suffix):
                        raise ConfigError(f"lists.json: {ident}: bad name in 'only': {suffix!r}")
        for cidr in entry.get("must_cover", []):
            try:
                ipaddress.ip_network(cidr, strict=True)
            except ValueError:
                raise ConfigError(f"lists.json: {ident}: must_cover is not a network: {cidr!r}")
        lists[ident] = entry
    additions = parse_additions((data / "additions.tsv").read_text(encoding="utf-8"), own_sources)
    return Config(sources, lists, additions, own_sources)


# ------------------------------------------------------------------------------------------------------------------------------ fetching
class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """A list decides what the routers send through the VPN: a redirect to plain http (open to a man in the middle) is refused."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "redirect to a non-https address", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


open_url = urllib.request.build_opener(HttpsOnly).open


class UrlFetcher:
    def __init__(self, sources):
        self.sources = sources

    def __call__(self, source, path):
        url = self.sources[source]["url"].replace("{path}", path)
        reason = "network"
        for wait in FETCH_TRIES:
            if wait:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/plain, */*"})
                with open_url(req, timeout=30) as resp:
                    body = resp.read(MAX_SOURCE_BYTES + 1)
                if len(body) > MAX_SOURCE_BYTES:
                    raise SourceProblem("too-big")
                return body
            except urllib.error.HTTPError as e:
                reason = f"http-{e.code}"
                if e.code < 500 and e.code != 429:
                    break
            except (OSError, ValueError, http.client.HTTPException) as e:
                reason = "timeout" if isinstance(e, TimeoutError) or "timed out" in str(e) else "network"
        raise SourceProblem(reason)


class DirFetcher:
    """Offline: ``<dir>/<source id>/<path>`` instead of the network (tests, local runs on a snapshot)."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def __call__(self, source, path):
        target = self.folder / source / path
        try:
            data = target.read_bytes()
        except OSError:
            raise SourceProblem("not-in-snapshot")
        if len(data) > MAX_SOURCE_BYTES:
            raise SourceProblem("too-big")
        return data


def parse_input(data, as_kind):
    """Bytes of one source file -> (valid values, refused values); ``SourceProblem`` when the file is not the list we expect."""
    if b"\x00" in data:
        raise SourceProblem("bad-format")
    if HTML_START.match(data[:512].removeprefix(BOM)):
        raise SourceProblem("bad-format")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise SourceProblem("bad-format")
    lines = read_lines(text)
    if not lines:
        raise SourceProblem("empty")
    valid, refused = [], []
    for line in lines:
        if as_kind == "names":
            ok = is_domain(line)
        else:
            try:
                net = ipaddress.ip_network(line, strict=False)
                ok = as_kind == "cidr" or net.version == (6 if as_kind == "cidr6" else 4)
            except ValueError:
                ok = False
        (valid if ok else refused).append(line)
    if not valid:
        raise SourceProblem("bad-format")
    if len(refused) * MAX_REFUSED_SHARE > len(lines):
        raise SourceProblem("bad-format")
    return valid, refused


def fetch_all(config, fetch):
    """{(source, path): ("ok", valid, refused) | ("fail", reason)} for every input of an enabled source."""
    wanted = {}
    for entry in config.lists.values():
        for group in ("names", "subnets"):
            for item in entry.get(group, []):
                if config.sources[item["source"]].get("enabled", True):
                    wanted.setdefault((item["source"], item["path"]), item["as"])
    results = {}
    for (source, path), as_kind in sorted(wanted.items()):
        try:
            valid, refused = parse_input(fetch(source, path), as_kind)
            results[(source, path)] = ("ok", valid, refused)
        except SourceProblem as e:
            results[(source, path)] = ("fail", str(e))
    return results


# --------------------------------------------------------------------------------------------------------------------------- computing
KIND_OF = {"domains": "domain", "subnets4": "subnet4", "subnets6": "subnet6"}


class Built:
    """One output file: its lines and why it may not be trusted."""

    def __init__(self, lines):
        self.lines = lines
        self.failed = []                # [(label, reason, optional)] inputs that did not come
        self.invariant = []             # [text] something that must hold does not


def compute_list(ident, config, results):
    entry = config.lists.get(ident, {})
    add = config.additions.get(ident, {})
    out = {}
    names, v4, v6 = [], [], []
    failed = {"domains": [], "subnets4": [], "subnets6": []}
    refused = 0
    for item in entry.get("names", []):
        src = config.sources[item["source"]]
        if not src.get("enabled", True):
            continue
        res = results[(item["source"], item["path"])]
        label = f"{item['source']}:{item['path']}"
        if res[0] == "fail":
            failed["domains"].append((label, res[1], bool(src.get("optional"))))
            continue
        only = item.get("only")
        refused += len(res[2])
        names += [n for n in res[1] if only is None or any(covers(k, n) for k in only)]
    for item in entry.get("subnets", []):
        src = config.sources[item["source"]]
        if not src.get("enabled", True):
            continue
        res = results[(item["source"], item["path"])]
        label = f"{item['source']}:{item['path']}"
        targets = {"cidr4": ("subnets4",), "cidr6": ("subnets6",), "cidr": ("subnets4", "subnets6")}[item["as"]]
        if res[0] == "fail":
            for t in targets:
                failed[t].append((label, res[1], bool(src.get("optional"))))
            continue
        refused += len(res[2])
        v4 += res[1] if item["as"] != "cidr6" else []
        v6 += res[1] if item["as"] != "cidr4" else []
    names += [v for v, _ in add.get("domain", [])]
    v4 += [v for v, _ in add.get("subnet4", [])]
    v6 += [v for v, _ in add.get("subnet6", [])]
    domains = minimal(n for n in names if is_domain(n) and not is_reserved(n))
    sub4 = carve(nets(v4, 4), [v for v, _ in add.get("carve4", [])])
    sub6 = nets(v6, 6)
    for kind, lines in (("domains", domains), ("subnets4", sub4), ("subnets6", sub6)):
        b = Built(lines)
        b.failed = failed[kind]
        out[f"{ident}.{kind}"] = b
    for cidr in entry.get("must_cover", []):
        need = ipaddress.ip_network(cidr)
        have = [ipaddress.ip_network(n) for n in out[f"{ident}.subnets{need.version}"].lines]
        if not any(need.subnet_of(h) for h in have if h.version == need.version):
            out[f"{ident}.subnets{need.version}"].invariant.append(f"{cidr} is not covered")
    return out, refused


def overlaps(config, computed):
    """Names that two services of different families both list (the router gives a name to the app with the lower priority number)."""
    owners, found = {}, []
    for ident, entry in config.lists.items():
        if entry["kind"] != "service":
            continue
        for d in computed.get(f"{ident}.domains", Built([])).lines:
            for other, (owner, fam) in owners.items():
                if owner != ident and (covers(other, d) or covers(d, other)) and (fam is None or fam != entry.get("family")):
                    found.append(f"{d} ({ident}) overlaps {other} ({owner})")
        for d in computed.get(f"{ident}.domains", Built([])).lines:
            owners[d] = (ident, entry.get("family"))
    return sorted(set(found))


def text_of(lines):
    return "".join(line + "\n" for line in lines).encode("utf-8")


def count_lines(data):
    return sum(1 for line in data.decode("utf-8", "replace").split("\n") if line.strip())


# ------------------------------------------------------------------------------------------------------------------------ publication
def decide(computed, previous):
    """-> ({name: bytes} the files of the build, [kept], [missing], [degraded])."""
    final, kept, missing, degraded = {}, [], [], []
    for name in sorted(computed):
        b = computed[name]
        old = previous.get(name)
        new = text_of(b.lines)
        hard = [f for f in b.failed if not f[2]]
        soft = [f for f in b.failed if f[2]]
        reason = detail = None
        if b.invariant:
            reason, detail = "invariant", "; ".join(b.invariant)
        elif hard or (soft and old is not None):
            reason, detail = "source-failed", "; ".join(f"{label}: {why}" for label, why, _ in hard + soft)
        elif not b.lines:
            if old is not None:
                reason, detail = "empty", "the new file has no lines"
        elif old is not None and len(b.lines) * 2 < count_lines(old):
            reason, detail = "shrunk", f"{count_lines(old)} -> {len(b.lines)} lines"
        elif len(new) > MAX_FILE_BYTES:
            reason, detail = "too-big", f"{len(new)} bytes"
        if reason:
            if old is not None:
                final[name] = old
                kept.append({"file": name, "reason": reason, "detail": detail})
            elif reason in ("source-failed", "invariant", "too-big"):
                missing.append({"file": name, "reason": reason, "detail": detail})
            continue
        if b.lines:
            final[name] = new
            if soft:
                degraded.append({"file": name, "detail": "; ".join(f"{label}: {why}" for label, why, _ in soft)})
    return final, kept, missing, degraded


def make_manifest(final, kept, degraded, warnings, results, built_at):
    files = {name: {"sha256": hashlib.sha256(data).hexdigest(), "lines": count_lines(data), "bytes": len(data)}
             for name, data in sorted(final.items())}
    sources = {}
    for (source, _), res in results.items():
        info = sources.setdefault(source, {"inputs": 0, "failed": 0})
        info["inputs"] += 1
        info["failed"] += res[0] == "fail"
    failures = sorted({f"{source}:{path}: {res[1]}" for (source, path), res in results.items() if res[0] == "fail"})
    manifest = {"format": FORMAT_VERSION, "version": built_at, "built_at": built_at, "generator": GENERATOR,
                "files": files, "kept": kept, "degraded": degraded, "warnings": warnings,
                "sources": dict(sorted(sources.items())), "failures": failures}
    return manifest


def render(manifest):
    return (json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=False) + "\n").encode("utf-8")


def same_but_time(a, b):
    skip = ("built_at", "version")
    return {k: v for k, v in a.items() if k not in skip} == {k: v for k, v in b.items() if k not in skip}


def read_previous(out):
    previous = {}
    if out.is_dir():
        for f in sorted(out.iterdir()):
            if f.is_file() and LIST_FILE.match(f.name):
                previous[f.name] = f.read_bytes()
    manifest = None
    try:
        manifest = json.loads((out / "manifest.json").read_bytes())
    except (OSError, ValueError):
        pass
    return previous, manifest


def write_all(out, final, manifest_bytes, previous):
    out.mkdir(parents=True, exist_ok=True)
    for name, data in final.items():
        if previous.get(name) != data:
            (out / name).write_bytes(data)
    for name in previous:
        if name not in final:
            (out / name).unlink()
    target = out / "manifest.json"
    if not target.is_file() or target.read_bytes() != manifest_bytes:
        target.write_bytes(manifest_bytes)


def build(root, out, fetch, now, log=print, annotations=False):
    """The whole build; returns the exit code. Writes nothing when the definitions are wrong."""
    try:
        config = load_config(root)
    except ConfigError as e:
        log(f"ERROR definitions: {e}")
        return EXIT_CONFIG
    results = fetch_all(config, fetch)
    ids = sorted(set(config.lists) | set(config.additions))
    computed, refused = {}, 0
    for ident in ids:
        built, bad = compute_list(ident, config, results)
        computed.update(built)
        refused += bad
    warnings = overlaps(config, computed)
    previous, old_manifest = read_previous(out)
    final, kept, missing, degraded = decide(computed, previous)
    built_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest = make_manifest(final, kept, degraded, warnings, results, built_at)
    if old_manifest is not None and same_but_time(old_manifest, manifest):
        manifest = old_manifest                      # nothing changed: no new time, no new commit
    manifest_bytes = render(manifest)
    failed_inputs = sum(r[0] == "fail" for r in results.values())
    changed = sorted(n for n, d in final.items() if previous.get(n) != d)
    required = [r for (source, _), r in results.items() if not config.sources[source].get("optional")]
    outage = bool(required) and all(r[0] == "fail" for r in required)       # no source that matters could be read at all
    total = sum(len(d) for d in final.values())
    heavy = total > MAX_TOTAL_BYTES
    if not missing and not outage and not heavy:
        write_all(out, final, manifest_bytes, previous)
    note = lambda level, text: log(f"::{level} title=lists::{text}" if annotations else f"{level.upper()} {text}")
    for k in kept:
        note("warning", f"kept {k['file']}: {k['reason']} ({k['detail']})")
    for m in missing:
        note("error", f"missing {m['file']}: {m['reason']} ({m['detail']}), no previous build to keep")
    for d in degraded:
        note("warning", f"built without a supplement {d['file']}: {d['detail']}")
    for w in warnings:
        note("warning", "name overlap " + w)
    log(f"inputs {len(results)}, failed {failed_inputs}, refused lines {refused}; lists {len(ids)}, files {len(final)}, "
        f"changed {len(changed)}, kept {len(kept)}, missing {len(missing)}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Lists build {built_at}\n\nfiles {len(final)}, changed {len(changed)}, kept {len(kept)}, missing {len(missing)}, "
                     f"failed inputs {failed_inputs}\n\n" + "".join(f"- kept `{k['file']}`: {k['reason']} ({k['detail']})\n" for k in kept))
    if heavy:
        note("error", f"all lists together are {total} bytes, over {MAX_TOTAL_BYTES}: nothing is published, the previous lists stay")
    if missing or heavy:
        return EXIT_MISSING
    if outage:
        note("error", "no source could be read: nothing is published, the previous lists stay")
        return EXIT_OUTAGE
    return EXIT_OK


def probe(root, fetch, log=print):
    """Download every source file the definitions name (also of disabled sources) and say what came; nothing is written."""
    config = load_config(root)
    bad = 0
    wanted = {}
    for entry in config.lists.values():
        for group in ("names", "subnets"):
            for item in entry.get(group, []):
                wanted.setdefault((item["source"], item["path"]), item["as"])
    for (source, path), as_kind in sorted(wanted.items()):
        enabled = config.sources[source].get("enabled", True)
        try:
            valid, refused = parse_input(fetch(source, path), as_kind)
            log(f"OK   {source}:{path}  {len(valid)} lines, {len(refused)} refused" + ("" if enabled else "  (source disabled)"))
        except SourceProblem as e:
            log(f"FAIL {source}:{path}  {e}" + ("" if enabled else "  (source disabled)"))
            bad += enabled
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="repository root (data/ lives here)")
    ap.add_argument("--out", default=None, help="output folder (default <root>/lists)")
    ap.add_argument("--from-dir", default=None, help="offline snapshot: <dir>/<source id>/<path>")
    ap.add_argument("--now", default=None, help="build time UTC as 2026-12-06T12:00:00Z (tests)")
    ap.add_argument("--annotations", action="store_true", help="print GitHub Actions annotations")
    ap.add_argument("--probe-sources", action="store_true", help="only download and report, write nothing")
    args = ap.parse_args(argv)
    root = Path(args.root)
    out = Path(args.out) if args.out else root / "lists"
    if args.now:
        now = datetime.strptime(args.now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    else:
        now = datetime.now(timezone.utc)
    try:
        config = load_config(root)
    except ConfigError as e:
        print(f"ERROR definitions: {e}")
        return EXIT_CONFIG
    fetch = DirFetcher(args.from_dir) if args.from_dir else UrlFetcher(config.sources)
    if args.probe_sources:
        return probe(root, fetch)
    return build(root, out, fetch, now, annotations=args.annotations)


if __name__ == "__main__":
    sys.exit(main())
