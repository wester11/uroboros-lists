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


def look(get, base, manifest, signature, now):
    """What is wrong with one mirror, or None. ``manifest`` and ``signature``: the bytes the repository holds."""
    ours = json.loads(manifest)
    try:
        theirs, sig = get(base + "manifest.json"), get(base + "manifest.json.sig")
        settled = now - parse_stamp(ours["built_at"]) > LAG
        if theirs != manifest:
            try:
                version = str(json.loads(theirs)["version"])
            except (ValueError, KeyError, TypeError):
                return "the manifest is not readable"
            if version > ours["version"]:
                return None                       # a build made while we were looking
            return f"stays at the build of {version}" if settled else None
        if sig != signature:
            return "the signature is of another build" if settled else None
        names = sorted(ours["files"])
        for name in {names[now.toordinal() % len(names)], names[len(names) // 2]}:
            if hashlib.sha256(get(base + name)).hexdigest() != ours["files"][name]["sha256"] and settled:
                return f"{name} differs from the manifest"
    except SourceProblem as e:
        return str(e)
    return None


def check(get, folder, now):
    """``get(url)`` -> bytes or ``SourceProblem``. -> {"mirror:<id>": [what is wrong]} of the mirrors that are not well."""
    try:
        manifest, signature = (folder / "manifest.json").read_bytes(), (folder / "manifest.json.sig").read_bytes()
    except OSError:
        return {}                                 # nothing is published yet
    found = {}
    for ident, base in MIRRORS.items():
        wrong = look(get, base, manifest, signature, now)
        if wrong:
            found["mirror:" + ident] = [wrong]
    return found
