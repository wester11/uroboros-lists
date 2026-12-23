#!/usr/bin/env python3
"""UROBOROS lists builder: service lists (domains, IPv4/IPv6 subnets) from public sources and our own additions.

Python 3 standard library only. Reads the definitions in ``data/`` and writes ``lists/<id>.domains|subnets4|subnets6`` plus
``lists/manifest.json`` (build time UTC, format version, sha256 and line count of every file, what was kept from the last build).

A source that did not download, gave something that is not a list, or suddenly gives half of what it gave (or twice as much), is replaced by
its last good copy (``status/sources``): the other sources of the same list stay fresh. No file is ever replaced by a worse one: it
keeps the previous build when
  * a source it is built from is broken and there is no good copy of it;
  * the new file is empty, has less than half of the previous lines, or is larger than a router takes;
  * an address that must be covered (e.g. Telegram data centres) is not covered any more.
A service gets at most as many names as a router can check for the bypass (``MAX_SERVICE_NAMES``): the names that came last wait outside.
Every name of a source passes the guards (``guards.py``): no zones, no shared networks, no Russian banks, shops and state services, and no
name of another service. The reasons go to the log (GitHub annotations with ``--annotations``) and to ``status/last_check.json``.
A file that cannot be built and has no previous build is *missing*: the run ends with exit code 4 and the workflow commits nothing.

    python3 generator/build_lists.py                       build into lists/ from the network
    python3 generator/build_lists.py --from-dir SNAPSHOT   offline: SNAPSHOT/<source id>/<path> instead of the network
    python3 generator/build_lists.py --probe-sources       download every source (also disabled ones) and report, write nothing
    python3 generator/build_lists.py --accept v2fly        believe a source that shrank or grew at once (after a look at it)

Exit codes: 0 ok (kept files are warnings), 2 definitions are wrong, 3 no source could be read (nothing changed), 4 a file is missing.
"""

import argparse
from datetime import datetime, timezone
import fnmatch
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

sys.path.insert(0, str(Path(__file__).resolve().parent))        # «python -I» leaves the folder of the script out
import guards as guard_rules
import mirrors
import readers
from readers import SourceProblem, is_domain, parse_input, read_lines
import state

FORMAT_VERSION = 1
GENERATOR = "build_lists.py/2"
ROOT = Path(__file__).resolve().parents[1]
USER_AGENT = "list-fetch/1.0"
MAX_SOURCE_BYTES = 32 * 1024 * 1024
# what a router accepts (lib/lists.uc FILE_MAX, TOTAL_MAX, FILES_MAX): never publish what it would refuse
MAX_FILE_BYTES = MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_FILES = 400
MAX_SERVICE_NAMES = 64           # the bypass of a router checks at most so many names of one service (its strategy pack, «hosts»)
FETCH_TRIES = (0, 2, 6)          # seconds to wait before each try
EXIT_OK, EXIT_CONFIG, EXIT_OUTAGE, EXIT_MISSING = 0, 2, 3, 4

LIST_ID = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
LIST_FILE = re.compile(r"[a-z][a-z0-9_]{0,47}\.(domains|subnets4|subnets6)\Z")
SOURCE_REF = re.compile(r"([a-z0-9][a-z0-9._-]{0,63})(?::([^\t\r\n]{1,200}))?\Z")
KINDS = ("domain", "subnet4", "subnet6", "carve4")
ARCHIVE = "archive.tar.gz"       # the path of a source that is one archive


class ConfigError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------------------------ name and network rules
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


# ------------------------------------------------------------------------------------------------------------------------ definitions
class Config:
    def __init__(self, sources, lists, additions, own_sources, guards):
        self.sources = sources            # {id: dict} the sources that are downloaded
        self.lists = lists                # {id: dict} the lists that have inputs from sources
        self.additions = additions        # {list id: {kind: [(value, source ref)]}}
        self.own_sources = own_sources    # {id: dict} where our own rows come from
        self.guards = guards              # guards.Guards: what never gets into a list

    def entry(self, ident):
        """The definition of a list; one made of our own rows only is a service."""
        return self.lists.get(ident, {"id": ident, "kind": "service"})

    def ids(self):
        """Every list, in the order of the definitions, then the ones made of our own rows only."""
        return list(self.lists) + sorted(set(self.additions) - set(self.lists))

    def inputs(self):
        """{(source, label): input} of every source file the lists and the guards want."""
        items = [i for e in self.lists.values() for g in ("names", "subnets") for i in e.get(g, [])] + self.guards.live
        return {(i["source"], label_of(i)): i for i in items}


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


def label_of(item):
    """The name of an input inside its source: the path and what is taken of it."""
    return item["path"] + ("#" + item["pick"] if item.get("pick") else "") + ("+tree" if item["as"] == "v2fly-tree" else "")


def check_input(item, group, where, sources):
    src = sources.get(item.get("source"))
    if src is None:
        raise ConfigError(f"{where}: unknown source {item.get('source')!r}")
    kinds = readers.NAME_KINDS if group == "names" else readers.NET_KINDS
    if item.get("as") not in kinds or bool(src.get("archive")) != str(item["as"]).startswith("v2fly"):
        raise ConfigError(f"{where}: bad 'as' in {group}: {item.get('as')!r}")
    if not item.get("path"):
        raise ConfigError(f"{where}: an input without path")
    for suffix in item.get("only") or []:
        if not is_domain(suffix):
            raise ConfigError(f"{where}: bad name in 'only': {suffix!r}")
    for name in item.get("skip") or []:
        if not is_domain(name) and "*" not in name:
            raise ConfigError(f"{where}: bad name in 'skip': {name!r}")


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
        pinned = s.get("license_file")
        if pinned is not None and not (pinned.get("path") and re.fullmatch(r"[0-9a-f]{64}", pinned.get("sha256", ""))):
            raise ConfigError("sources.json: license_file needs a path and a sha256: " + s["id"])
        sources[s["id"]] = s
    own_sources = reg.get("own", {})
    if not isinstance(own_sources, dict) or not own_sources:
        raise ConfigError("sources.json: 'own' must name where our own rows come from")
    for ident, info in own_sources.items():
        if not SOURCE_REF.match(ident) or ":" in ident or not info.get("title"):
            raise ConfigError("sources.json: bad own source " + ident)
    guards = guard_rules.Guards(read_json(data / "guards.json"))
    for item in guards.live:
        check_input(item, "names", "guards.json", sources)
    lists = {}
    for entry in read_json(data / "lists.json").get("lists", []):
        ident = entry.get("id", "")
        if not LIST_ID.match(ident) or ident in lists:
            raise ConfigError(f"lists.json: bad or repeated list id {ident!r}")
        if entry.get("kind") not in ("service", "community"):
            raise ConfigError(f"lists.json: {ident}: kind must be service or community")
        for name in entry.get("allow", []):
            if not is_domain(name.removeprefix(".")):
                raise ConfigError(f"lists.json: {ident}: bad name in 'allow': {name!r}")
        for group in ("names", "subnets"):
            for item in entry.get(group, []):
                check_input(item, group, f"lists.json: {ident}", sources)
        for cidr in entry.get("must_cover", []):
            try:
                ipaddress.ip_network(cidr, strict=True)
            except ValueError:
                raise ConfigError(f"lists.json: {ident}: must_cover is not a network: {cidr!r}")
        lists[ident] = entry
    additions = parse_additions((data / "additions.tsv").read_text(encoding="utf-8"), own_sources)
    config = Config(sources, lists, additions, own_sources, guards)
    for ident, kinds in additions.items():
        for value, _ in kinds.get("domain", []):
            why = "reserved" if is_reserved(value) else guards.refuse(value, config.entry(ident))
            if why:
                raise ConfigError(f"additions.tsv: {value} may not be in {ident}: {why} (data/guards.json)")
    return config


# ------------------------------------------------------------------------------------------------------------------------------ fetching
class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """A list decides what the routers send through the VPN: a redirect to plain http (open to a man in the middle) is refused."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "redirect to a non-https address", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


open_url = urllib.request.build_opener(HttpsOnly).open


def get_url(url):
    reason = "network"
    for wait in FETCH_TRIES:
        if wait:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/plain, */*"})
            with open_url(req, timeout=30) as resp:
                body = resp.read(MAX_SOURCE_BYTES + 1)
                missing = resp.length
            if len(body) > MAX_SOURCE_BYTES:
                raise SourceProblem("too-big")
            if missing:                              # the connection broke off before the announced length; read(n) keeps silent about it
                raise http.client.IncompleteRead(body, missing)
            return body
        except urllib.error.HTTPError as e:
            reason = f"http-{e.code}"
            if e.code < 500 and e.code != 429:
                break
        except (OSError, ValueError, http.client.HTTPException) as e:
            reason = "timeout" if isinstance(e, TimeoutError) or "timed out" in str(e) else "network"
    raise SourceProblem(reason)


class UrlFetcher:
    def __init__(self, sources):
        self.sources = sources

    def __call__(self, source, path):
        return get_url(self.sources[source]["url"].replace("{path}", path))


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


def open_source(src, fetch):
    """The licence of a source is part of its content: another text means the data may not be taken until a person has read it."""
    files = readers.unpack(fetch(src["id"], ARCHIVE), src["archive"]) if src.get("archive") else {}
    pinned = src.get("license_file")
    if pinned:
        try:
            text = files.get(pinned["path"], b"") if src.get("archive") else fetch(src["id"], pinned["path"])
        except SourceProblem as e:
            raise SourceProblem(f"license {e}")
        if hashlib.sha256(text.replace(b"\r\n", b"\n")).hexdigest() != pinned["sha256"]:
            raise SourceProblem("license-changed")
    return files


def fetch_all(config, fetch):
    """{(source, label): ("ok", valid, refused) | ("fail", reason)} for every input of an enabled source."""
    results, opened, bodies = {}, {}, {}
    for (source, label), item in sorted(config.inputs().items()):
        src = config.sources[source]
        if not src.get("enabled", True):
            continue
        try:
            if source not in opened:
                try:
                    opened[source] = open_source(src, fetch)
                except SourceProblem as e:
                    opened[source] = str(e)
            files = opened[source]
            if isinstance(files, str):
                raise SourceProblem(files)
            if src.get("archive"):
                read = readers.read_v2fly_tree if item["as"] == "v2fly-tree" else readers.read_v2fly
                valid, refused = read(files, src["archive"], item["path"])
                if not valid:
                    raise SourceProblem("empty")
            else:
                if (source, item["path"]) not in bodies:
                    bodies[(source, item["path"])] = fetch(source, item["path"])
                valid, refused = parse_input(bodies[(source, item["path"])], item["as"], item.get("pick"))
            results[(source, label)] = ("ok", valid, refused)
        except SourceProblem as e:
            results[(source, label)] = ("fail", str(e))
    return results


# --------------------------------------------------------------------------------------------------------------------------- computing
class Built:
    """One output file: its lines and why it may not be trusted."""

    def __init__(self, lines):
        self.lines = lines
        self.failed = []                # [(label, reason, optional)] inputs that did not come
        self.invariant = []             # [text] something that must hold does not
        self.rest = []                  # names of the inputs with ``rest``: only what no other list holds (``add_rest``)


def skipped(name, item):
    """``skip`` of an input: names (with everything below them) and patterns with ``*`` that were looked at and left out by hand."""
    return any(fnmatch.fnmatchcase(name, s) if "*" in s else covers(s, name) for s in item.get("skip", []))


def compute_list(ident, config, results):
    """-> ({file name: Built}, refused lines, [(name, why)] the names the guards left out)."""
    entry = config.entry(ident)
    add = config.additions.get(ident, {})
    out, left_out = {}, []
    names, v4, v6, rest = [], [], [], []
    failed = {"domains": [], "subnets4": [], "subnets6": []}
    refused = 0
    for group in ("names", "subnets"):
        for item in entry.get(group, []):
            src = config.sources[item["source"]]
            if not src.get("enabled", True):
                continue
            res = results[(item["source"], label_of(item))]
            label = f"{item['source']}:{label_of(item)}"
            targets = {"names": ("domains",), "cidr4": ("subnets4",), "cidr6": ("subnets6",)}.get(
                "names" if group == "names" else item["as"], ("subnets4", "subnets6"))
            if res[0] == "fail":
                for t in targets:
                    failed[t].append((label, res[1], bool(src.get("optional"))))
                continue
            refused += len(res[2])
            if group == "names":
                only = item.get("only")
                for n in res[1]:
                    if (only is not None and not any(covers(k, n) for k in only)) or skipped(n, item):
                        continue
                    why = "reserved" if is_reserved(n) else config.guards.refuse(n, entry)
                    if why:
                        left_out.append((n, why))
                    else:
                        (rest if item.get("rest") else names).append(n)
            else:
                v4 += res[1] if "subnets4" in targets else []
                v6 += res[1] if "subnets6" in targets else []
    names += [v for v, _ in add.get("domain", [])]
    v4 += [v for v, _ in add.get("subnet4", [])]
    v6 += [v for v, _ in add.get("subnet6", [])]
    domains = minimal(names)
    sub4 = carve(nets(v4, 4), [v for v, _ in add.get("carve4", [])])
    sub6 = nets(v6, 6)
    for kind, lines in (("domains", domains), ("subnets4", sub4), ("subnets6", sub6)):
        b = Built(lines)
        b.failed = failed[kind]
        b.rest = minimal(rest) if kind == "domains" else []
        out[f"{ident}.{kind}"] = b
    for cidr in entry.get("must_cover", []):
        need = ipaddress.ip_network(cidr)
        have = [ipaddress.ip_network(n) for n in out[f"{ident}.subnets{need.version}"].lines]
        if not any(need.subnet_of(h) for h in have if h.version == need.version):
            out[f"{ident}.subnets{need.version}"].invariant.append(f"{cidr} is not covered")
    return out, refused, sorted(set(left_out))


def add_rest(config, computed):
    """An input with ``rest`` is a mixed list of somebody else (YouTube beside a shop): of it a list takes only what no other list of ours holds.

    A name that stands above a name of a service is left out too: it would take the whole service along."""
    held, above = {}, set()
    for ident in config.ids():
        lines = computed[f"{ident}.domains"].lines
        held[ident] = set(lines)
        if config.entry(ident)["kind"] == "service":
            above |= {s for n in lines for s in guard_rules.suffixes(n)[1:]}
    for ident in config.ids():
        b = computed[f"{ident}.domains"]
        if b.rest:
            others = [held[i] for i in held if i != ident and not config.entry(i).get("russian_ok")]
            free = [n for n in b.rest if n not in above and not any(s in o for s in guard_rules.suffixes(n) for o in others)]
            b.lines = minimal(b.lines + free)


def separate(config, computed, previous):
    """No name belongs to two services unless ``together`` of the guards says so: the other one loses it. -> [text] what was taken out.

    The name stays with the list where it is our own row, else where the last build had it, else with the first of the definitions."""
    order = [i for i in config.ids() if config.entry(i)["kind"] == "service" and f"{i}.domains" in computed]
    own = {(i, v) for i in order for v, _ in config.additions.get(i, {}).get("domain", [])}
    before = {i: set(read_lines(previous.get(f"{i}.domains", b"").decode("utf-8", "replace"))) for i in order}
    owners = {}
    for ident in order:
        for name in computed[f"{ident}.domains"].lines:
            owners.setdefault(name, []).append(ident)
    rank = lambda claim: (0 if claim in own else 1 if claim[1] in before[claim[0]] else 2, order.index(claim[0]))
    losers = {}
    for name, lists in owners.items():
        for above in guard_rules.suffixes(name):
            for other in owners.get(above, []):
                for ident in lists:
                    if ident == other or config.guards.may_share(above, {ident, other}):
                        continue
                    loser = max((ident, name), (other, above), key=rank)
                    losers[loser] = other if loser == (ident, name) else ident
    for ident, name in losers:
        computed[f"{ident}.domains"].lines.remove(name)
    return sorted(f"{name} left out of {ident}: it belongs to {winner}" for (ident, name), winner in losers.items())


def fit(config, computed, previous):
    """A service with more names than a router can check gives up the ones that came last; the rest of its list stays fresh. -> [text]

    Our own rows stay first, then what the last build had (also under a wider or a narrower name), then the new names, the shortest first."""
    said = []
    for ident in config.ids():
        file = f"{ident}.domains"
        lines = computed[file].lines
        if config.entry(ident)["kind"] != "service" or len(lines) <= MAX_SERVICE_NAMES:
            continue
        own = [v for v, _ in config.additions.get(ident, {}).get("domain", [])]
        had = read_lines(previous.get(file, b"").decode("utf-8", "replace"))
        rank = lambda n: (0 if any(covers(n, o) for o in own) else 1 if any(covers(n, h) or covers(h, n) for h in had) else 2, n.count("."), n)
        lines.sort(key=rank)
        surplus = lines[MAX_SERVICE_NAMES:]
        del lines[MAX_SERVICE_NAMES:]
        lines.sort()
        said.append(f"{file}: too many names, a router checks {MAX_SERVICE_NAMES} of one service; left out {len(surplus)}: {' '.join(sorted(surplus)[:20])}")
    return said


def text_of(lines):
    return "".join(line + "\n" for line in lines).encode("utf-8")


def count_lines(data):
    return sum(1 for line in data.decode("utf-8", "replace").split("\n") if line.strip())


# ------------------------------------------------------------------------------------------------------------------------ publication
def decide(computed, previous, accepted=()):
    """-> ({name: bytes} the files of the build, [kept], [missing], [degraded]).

    ``accepted``: the files that may shrink (a person looked at the source)."""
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
        elif old is not None and name not in accepted and len(b.lines) * 2 < count_lines(old):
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


def make_manifest(final, kept, degraded, warnings, built_at):
    """What the routers read. Nothing of a passing trouble of a source is here: the manifest changes only when the lists do."""
    files = {name: {"sha256": hashlib.sha256(data).hexdigest(), "lines": count_lines(data), "bytes": len(data)}
             for name, data in sorted(final.items())}
    return {"format": FORMAT_VERSION, "version": built_at, "built_at": built_at, "generator": GENERATOR,
            "files": files, "kept": kept, "degraded": degraded, "warnings": warnings}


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


def differences(before, after):
    """{file: (added lines, removed lines)} of two builds, only the files that differ."""
    out = {}
    for name in sorted(set(before) | set(after)):
        a, b = (set(read_lines(d.get(name, b"").decode("utf-8", "replace"))) for d in (before, after))
        if a != b:
            out[name] = (sorted(b - a), sorted(a - b))
    return out


def brief(problems):
    """Forty files of one source that failed for one reason are one line."""
    out = {}
    for source, rows in problems.items():
        reasons = {why for _, why in rows}
        out[source] = [f"{len(rows)} files: {why}" for why in reasons] if len(reasons) == 1 and len(rows) > 3 else [f"{label}: {why}" for label, why in rows]
    return out


def is_accepted(key, accept):
    source, label = key
    return any(a in (source, f"{source}:{label}") for a in accept)


def build(root, out, fetch, now, log=print, annotations=False, status=None, accept=(), look=None):
    """The whole build; returns the exit code. Writes nothing when the definitions are wrong.

    ``status``: the folder of the last good copies and of ``last_check.json`` (None: nothing is remembered); ``accept``: the sources
    («id» or «id:path») whose sudden change is believed; ``look``: () -> {"mirror:<id>": [what is wrong]}."""
    try:
        config = load_config(root)
    except ConfigError as e:
        log(f"ERROR definitions: {e}")
        return EXIT_CONFIG
    note = lambda level, text: log(f"::{level} title=lists::{text}" if annotations else f"{level.upper()} {text}")
    raw, inputs = fetch_all(config, fetch), config.inputs()
    store = state.Store(status / "sources" if status else None)
    store.load(raw)
    results, problems = {}, {}
    for key, res in raw.items():
        nets_in, src = inputs[key]["as"] in readers.NET_KINDS, config.sources[key[0]]
        results[key], wrong = store.settle(key, res, nets_in, now, is_accepted(key, accept), src.get("every_days", 0))
        if wrong:
            problems.setdefault(key[0], []).append((key[1], wrong))
    problems = brief(problems)
    required = [key for key in raw if not config.sources[key[0]].get("optional")]
    down = lambda keys, answers: bool(keys) and all(answers[key][0] == "fail" for key in keys)
    # nothing at all could be read, or no source that matters and there are no good copies of them either
    outage = down(list(raw), raw) or (down(required, raw) and any(results[key][0] == "fail" for key in required))
    for item in config.guards.live:
        res = results.get((item["source"], label_of(item)), ("fail", "off"))
        if res[0] == "ok":
            config.guards.add_russian(res[1])
    computed, refused, left_out = {}, 0, []
    for ident in config.ids():
        built, bad, guarded = compute_list(ident, config, results)
        computed.update(built)
        refused += bad
        left_out += [(ident, name, why) for name, why in guarded]
    previous, old_manifest = read_previous(out)
    add_rest(config, computed)
    warnings = separate(config, computed, previous)
    crowded = fit(config, computed, previous)
    may_shrink = {f"{i}.{kind}" for i, e in config.lists.items() for g in ("names", "subnets") for item in e.get(g, [])
                  if is_accepted((item["source"], label_of(item)), accept) for kind in ("domains", "subnets4", "subnets6")}
    final, kept, missing, degraded = decide(computed, previous, may_shrink)
    stuck = [f"{k['file']}: {k['reason']} ({k['detail']})" for k in kept if k["reason"] != "source-failed"]
    if stuck or crowded:
        problems["lists"] = stuck + crowded          # a list that stands still or is too long for a reason of ours: a person has to look at it
    built_at = state.stamp(now)
    manifest = make_manifest(final, kept, degraded, warnings, built_at)
    if old_manifest is not None and same_but_time(old_manifest, manifest):
        manifest = old_manifest                      # nothing changed: no new time, no new commit
    manifest_bytes = render(manifest)
    changed = differences(previous, final)
    total = sum(len(d) for d in final.values())
    heavy = total > MAX_TOTAL_BYTES or len(final) > MAX_FILES
    if look is not None:
        problems.update(look())
    if not missing and not heavy:
        if not outage:
            write_all(out, final, manifest_bytes, previous)
        if status is not None:
            path = status / "last_check.json"
            check = state.next_check(state.read_check(path), problems, now, version=(old_manifest or manifest)["version"] if outage else manifest["version"],
                                     files=len(final), sources=len({s for s, _ in raw}), outage=outage, lists_changed=not outage and manifest is not old_manifest)
            if check is not None:
                state.write_check(path, check)
                store.save()
    for source, what in sorted(problems.items()):
        note("warning", f"{source}: {'; '.join(what)}")
    for k in kept:
        note("warning", f"kept {k['file']}: {k['reason']} ({k['detail']})")
    for m in missing:
        note("error", f"missing {m['file']}: {m['reason']} ({m['detail']}), no previous build to keep")
    for d in degraded:
        note("warning", f"built without a supplement {d['file']}: {d['detail']}")
    for w in warnings:
        note("warning", w)
    for ident, name, why in left_out:
        log(f"left out {name} of {ident}: {why}")
    failed_inputs = sum(r[0] == "fail" for r in raw.values())
    log(f"inputs {len(raw)}, failed {failed_inputs}, refused lines {refused}; lists {len(config.ids())}, files {len(final)}, "
        f"changed {len(changed)}, kept {len(kept)}, missing {len(missing)}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Lists build {built_at}\n\nfiles {len(final)}, changed {len(changed)}, kept {len(kept)}, missing {len(missing)}, "
                     f"failed inputs {failed_inputs}\n\n" + "".join(f"- **{s}**: {'; '.join(what)}\n" for s, what in sorted(problems.items()))
                     + "".join(f"- kept `{k['file']}`: {k['reason']} ({k['detail']})\n" for k in kept)
                     + "".join(f"- `{n}`: +{len(a)} -{len(b)} {' '.join(a[:30])}\n" for n, (a, b) in changed.items()))
    if heavy:
        note("error", f"{len(final)} lists, {total} bytes together ({MAX_FILES} and {MAX_TOTAL_BYTES} at most): nothing is published, the previous lists stay")
    if missing or heavy:
        return EXIT_MISSING
    if outage:
        note("warning", "no source that matters could be read: nothing is published, the previous lists stay")
        return EXIT_OUTAGE
    return EXIT_OK


def probe(root, fetch, log=print):
    """Download every source file the definitions name (also of disabled sources) and say what came; nothing is written."""
    config = load_config(root)
    on = {i for i, s in config.sources.items() if s.get("enabled", True)}
    for s in config.sources.values():
        s["enabled"] = True
    bad = 0
    for (source, label), res in sorted(fetch_all(config, fetch).items()):
        off = "" if source in on else "  (source disabled)"
        if res[0] == "ok":
            log(f"OK   {source}:{label}  {len(res[1])} lines, {len(res[2])} refused{off}")
        else:
            log(f"FAIL {source}:{label}  {res[1]}{off}")
            bad += source in on
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="repository root (data/ lives here)")
    ap.add_argument("--out", default=None, help="output folder (default <root>/lists)")
    ap.add_argument("--status", default=None, help="folder of the last good copies and last_check.json (default <root>/status; '-': remember nothing)")
    ap.add_argument("--from-dir", default=None, help="offline snapshot: <dir>/<source id>/<path>")
    ap.add_argument("--now", default=None, help="build time UTC as 2026-12-06T12:00:00Z (tests)")
    ap.add_argument("--accept", action="append", default=[], help="believe the sudden change of a source: <source id> or <source id>:<path>")
    ap.add_argument("--mirrors", action="store_true", help="also look whether the three mirrors give what lists/ holds")
    ap.add_argument("--annotations", action="store_true", help="print GitHub Actions annotations")
    ap.add_argument("--probe-sources", action="store_true", help="only download and report, write nothing")
    args = ap.parse_args(argv)
    root = Path(args.root)
    out = Path(args.out) if args.out else root / "lists"
    status = None if args.status == "-" else Path(args.status) if args.status else root / "status"
    now = state.parse_stamp(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        ap.error("--now: a time like 2026-12-06T12:00:00Z")
    try:
        config = load_config(root)
    except ConfigError as e:
        print(f"ERROR definitions: {e}")
        return EXIT_CONFIG
    fetch = DirFetcher(args.from_dir) if args.from_dir else UrlFetcher(config.sources)
    if args.probe_sources:
        return probe(root, fetch)
    known = state.builds_of(state.read_check(status / "last_check.json")) if status else []
    look = (lambda: mirrors.check(get_url, out, now, known)) if args.mirrors else None
    return build(root, out, fetch, now, annotations=args.annotations, status=status, accept=[a for a in args.accept if a], look=look)


if __name__ == "__main__":
    sys.exit(main())
