"""What never gets into a list, whatever a source says. The data is ``data/guards.json``; Python 3 standard library only.

A list decides what the routers send through the VPN, so one wrong name is worse than a missing one:

* ``zone``: a whole country or registry zone (``co.uk``, ``com.ru``);
* ``shared``: a delivery network, a cloud, a hosting or a common part of sites. The name itself never belongs to one service; a customer's own
  host below it (``audio-ak-spotify-com.akamaized.net``) may, when the list says so;
* ``giant``: the root of a whole company (``google.com``): the services of the company have names of their own;
* ``russian``: banks, state services, shops and other Russian sites that must stay on the ordinary line; in the list of a service also any
  name of a Russian zone.

An exception is written in the list itself (``allow`` in ``data/lists.json``): ``name.example`` lets exactly this name in, ``.name.example`` lets in
the hosts below it, but not the hosts every customer shares (the patterns of ``host``). ``russian_ok`` is for the two lists that are about Russian sites.
"""

import json
import re

# the registries that sell names one level lower: co.uk, com.tr, org.ua
ZONE = re.compile(r"(?:ac|biz|co|com|edu|gen|go|gob|gov|gouv|info|int|mil|ne|net|or|org)\.[a-z]{2}\Z")


def suffixes(name):
    """``a.b.c`` -> ``a.b.c``, ``b.c``, ``c``."""
    parts = name.split(".")
    return [".".join(parts[i:]) for i in range(len(parts))]


class Guards:
    def __init__(self, data):
        self.zones = set(data.get("zones", []))
        self.never = set(data.get("never", []))
        self.host = {root: [re.compile(p) for p in patterns] for root, patterns in data.get("host", {}).items()}
        self.giants = set(data.get("giants", []))
        self.russian_zones = set(data.get("russian_zones", []))
        self.russian = set(data.get("russian", []))
        self.live = data.get("russian_live", [])            # inputs of a source: more Russian names, fresh with every build
        self.together = {name: set(lists) for name, lists in data.get("together", {}).items()}
        roots = self.never | set(self.host) | self.giants
        self.above = {s for root in roots for s in suffixes(root)[1:] if "." in s} - roots      # windows.net holds blob.core.windows.net

    def add_russian(self, names):
        """The names a source knows as Russian. A zone alone (``ru``) says nothing here: ``russian_zones`` has its own rule."""
        self.russian |= {n for n in names if "." in n and n not in self.zones and not ZONE.match(n)}

    def refuse(self, name, entry):
        """Why ``name`` may not be in the list ``entry`` (its definition), or None when it may."""
        allow = entry.get("allow", [])
        if name in allow:
            return None
        if name in self.zones or ZONE.match(name):
            return "zone"
        if name in self.giants:
            return "giant"
        if name in self.above:
            return "shared"
        ends = suffixes(name)
        below = any("." + s in allow for s in ends[1:])
        for i, root in enumerate(ends):
            if root in self.never:
                return "shared"
            if root in self.host:
                head = ".".join(name.split(".")[:i])
                if not head or any(p.search(head) for p in self.host[root]):
                    return "shared"
                if entry.get("kind") == "service" and not below:
                    return "shared"
        if not entry.get("russian_ok"):
            if any(s in self.russian for s in ends):
                return "russian"
            if entry.get("kind") == "service" and ends[-1] in self.russian_zones:
                return "russian"
        return None

    def may_share(self, name, lists):
        """A name of several services is a rule written by hand (``together``), never an accident."""
        return any(set(lists) <= self.together.get(s, set()) for s in suffixes(name))


def load(path):
    return Guards(json.loads(path.read_text(encoding="utf-8")))
