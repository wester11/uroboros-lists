"""What the builder remembers between its runs (the folder ``status/``). Python 3 standard library only.

* ``status/sources/<source>/<file>.txt``: the last good content of every source file, as plain names or networks. A source that is down,
  or gives half of what it gave or twice as much at once, is replaced by this copy, so that the other sources of the same list stay fresh.
* ``status/last_check.json``: when the sources were last checked with success, and what is broken since when. It is written anew when the lists
  or the problems changed and once a day when nothing did: a sign of life for people. Routers do not read it, and the manifest they read stays as it was.
  Its ``builds`` are the times of the last builds: by them ``mirrors.py`` knows for how long a mirror has been behind.
"""

from datetime import datetime, timedelta, timezone
import json
import re

from readers import network

STAMP = "%Y-%m-%dT%H:%M:%SZ"
HEAD = re.compile(r"# taken (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\Z")
GROWN_SPARE = 20                    # a short list may grow by this much without being suspicious
BUILDS = 20                         # so many builds are remembered: at four a day five days, far more than a mirror may be late


def stamp(when):
    return when.strftime(STAMP)


def parse_stamp(text):
    try:
        return datetime.strptime(text, STAMP).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class Copy:
    def __init__(self, taken, values):
        self.taken, self.values = taken, values


def addresses(values):
    """How many addresses the networks hold: IPv4 and IPv6 apart (an IPv6 one counts its /64 networks)."""
    out = {4: 0, 6: 0}
    for v in values:
        net = network(v)
        if net is not None:
            out[net.version] += net.num_addresses if net.version == 4 else max(1, net.num_addresses >> 64)
    return out


def tidy(values, nets):
    """One spelling for the comparison and the file: sorted, without repeats, a network always with its prefix."""
    if not nets:
        return sorted(set(values))
    found = {network(v) for v in values} - {None}
    return [str(n) for n in sorted(found, key=lambda n: (n.version, int(n.network_address), n.prefixlen))]


def suspicious(new, old, nets):
    """Why the new content of a source may not be believed at once, or None."""
    if len(new) * 2 < len(old):
        return f"shrunk {len(old)} -> {len(new)}"
    if len(new) > len(old) * 2 + GROWN_SPARE:
        return f"grown {len(old)} -> {len(new)}"
    if nets:
        a, b = addresses(new), addresses(old)
        for version in (4, 6):
            if b[version] and a[version] > b[version] * 2:
                return f"grown to {a[version]} addresses of IPv{version} from {b[version]}"
            if a[version] * 2 < b[version]:
                return f"shrunk to {a[version]} addresses of IPv{version} from {b[version]}"
    return None


class Store:
    """The last good copies. ``folder`` None: nothing is remembered (a build beside the repository, tests)."""

    def __init__(self, folder):
        self.folder, self.copies = folder, {}

    def path(self, key):
        source, label = key
        return self.folder / source / (re.sub(r"[^A-Za-z0-9._-]", "_", label) + ".txt")

    def load(self, keys):
        for key in keys if self.folder is not None else ():
            try:
                lines = self.path(key).read_text(encoding="utf-8").split("\n")
            except (OSError, UnicodeDecodeError):
                continue
            head = HEAD.match(lines[0])
            values = [x for x in lines if x and not x.startswith("#")]
            if head and values:
                self.copies[key] = Copy(parse_stamp(head.group(1)), values)

    def settle(self, key, result, nets, now, accept=False, every_days=0):
        """What the build takes of one input. ``result`` is ("ok", valid, refused) or ("fail", reason) -> (the same shape, the problem or None)."""
        old = self.copies.get(key)
        problem = None
        if result[0] == "ok":
            values = tidy(result[1], nets)
            if old is not None and not accept:
                problem = suspicious(values, old.values, nets)
            if problem is None:
                if old is not None and not accept and (values == old.values or now - old.taken < timedelta(days=every_days)):
                    return ("ok", old.values, result[2]), None
                self.copies[key] = Copy(now, values)
                return ("ok", values, result[2]), None
        else:
            problem = result[1]
        return (("ok", old.values, []) if old is not None else ("fail", problem)), problem

    def save(self):
        for key, copy in self.copies.items():
            path = self.path(key)
            text = f"# taken {stamp(copy.taken)}\n" + "".join(v + "\n" for v in copy.values)
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
                path.write_bytes(text.encode("utf-8"))
        known = {self.path(key) for key in self.copies}
        for path in sorted(self.folder.glob("*/*.txt")):            # a copy of a source file no list asks for any more
            if path not in known:
                path.unlink()


# ------------------------------------------------------------------------------------------------------------------- the sign of life
def read_check(path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("problems"), list) else None
    except (OSError, ValueError):
        return None


def builds_of(check):
    """The versions of the last builds, the oldest first. A check written before they were kept knows only the last one."""
    known = (check or {}).get("builds")
    known = [*(known if isinstance(known, list) else []), (check or {}).get("lists_version")]
    return sorted({b for b in known if parse_stamp(b) is not None})


def next_check(old, problems, now, *, version, files, sources, outage, lists_changed):
    """-> the new content of ``last_check.json``, or None when the old one still says it all.

    ``problems`` is {source: [what is wrong]}. The day a source broke is kept until it is well again."""
    since = {p.get("source"): p.get("since") for p in (old or {}).get("problems", [])}
    rows = [{"source": s, "since": since.get(s) or stamp(now), "what": sorted(what)[:20]} for s, what in sorted(problems.items())]
    checked = parse_stamp((old or {}).get("checked_at"))
    due = old is None or lists_changed or set(since) != set(problems) or (not outage and (checked is None or checked.date() != now.date()))
    if not due:
        return None
    return {"format": 1, "checked_at": (old or {}).get("checked_at") if outage else stamp(now), "lists_version": version,
            "builds": sorted({*builds_of(old), version})[-BUILDS:], "files": files, "sources": sources, "problems": rows}


def write_check(path, check):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(check, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
