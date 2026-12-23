"""Do the three places the routers download from give what the repository holds? Python 3 standard library only.

A mirror nobody looks at can be broken for months (the release was: it had never been published), so every build looks at all three the way
a router does: the manifest, its signature and two lists of it. What is wrong becomes a problem of ``status/last_check.json``, next to the
problems of the sources; it never stops a build.
"""

from datetime import timedelta
import hashlib
import json

from readers import SourceProblem
from state import parse_stamp

MIRRORS = {            # the same three, in the same order, as in the router's lib/lists.uc
    "github": "https://raw.githubusercontent.com/wester11/uroboros-lists/main/lists/",
    "jsdelivr": "https://cdn.jsdelivr.net/gh/wester11/uroboros-lists@main/lists/",
    "release": "https://github.com/wester11/uroboros-lists/releases/latest/download/",
}
LAG = timedelta(hours=30)              # jsDelivr keeps a branch for 12 hours; a build older than this must be everywhere


def is_late(version, builds, now):
    """Has the mirror had the time to leave its build ``version``? ``builds``: the last builds, ours at the end.

    The age of our own build does not tell: the lists change about once a day, so ours is always young, and a mirror that stopped weeks ago would
    never be late. What counts is the first build the mirror did not take."""
    return now - parse_stamp(next((b for b in builds if b > version), builds[-1])) > LAG


def look(get, base, manifest, signature, now, builds):
    """What is wrong with one mirror, or None. ``manifest`` and ``signature``: the bytes the repository holds."""
    ours = json.loads(manifest)
    try:
        theirs, sig = get(base + "manifest.json"), get(base + "manifest.json.sig")
        settled = now - parse_stamp(ours["version"]) > LAG
        if theirs != manifest:
            try:
                version = str(json.loads(theirs)["version"])
            except (ValueError, KeyError, TypeError):
                version = ""
            if parse_stamp(version) is None:
                return "the manifest is not readable"
            if version > ours["version"]:
                return None                       # a build made while we were looking
            return f"stays at the build of {version}" if is_late(version, builds, now) else None
        if sig != signature:
            return "the signature is of another build" if settled else None
        names = sorted(ours["files"])
        for name in {names[now.toordinal() % len(names)], names[len(names) // 2]}:
            if hashlib.sha256(get(base + name)).hexdigest() != ours["files"][name]["sha256"] and settled:
                return f"{name} differs from the manifest"
    except SourceProblem as e:
        return str(e)
    return None


def check(get, folder, now, builds=()):
    """``get(url)`` -> bytes or ``SourceProblem``; ``builds``: the versions of the last builds (``state.builds_of``).

    -> {"mirror:<id>": [what is wrong]} of the mirrors that are not well."""
    try:
        manifest, signature = (folder / "manifest.json").read_bytes(), (folder / "manifest.json.sig").read_bytes()
        version = json.loads(manifest)["version"]
    except (OSError, ValueError, KeyError, TypeError):
        version = None
    if parse_stamp(version) is None:
        return {}                                 # nothing is published yet, or the manifest is damaged and this very build writes a new one
    found, builds = {}, sorted({b for b in builds if b < version} | {version})
    for ident, base in MIRRORS.items():
        wrong = look(get, base, manifest, signature, now, builds)
        if wrong:
            found["mirror:" + ident] = [wrong]
    return found
