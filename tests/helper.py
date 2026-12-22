"""A small repository made in a temporary folder: made-up sources, two services and one common list. No network."""

import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))

import build_lists as B
from readers import SourceProblem

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
LICENSE = b"Do what you like\n"


def archive(files):
    """A .tar.gz as GitHub makes it: everything below one top folder."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            data = text if isinstance(text, bytes) else text.encode()
            info = tarfile.TarInfo("repo-main/" + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def lines(*names):
    return "".join(n + "\n" for n in names).encode()


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out, self.status = self.root / "lists", self.root / "status"
        (self.root / "data").mkdir()
        base = {"title": "t", "license": "free", "refresh": "daily"}
        self.sources = {"format": 1, "own": {"own": {"title": "ours"}}, "fetched": [
            {**base, "id": "main", "url": "https://main.example/{path}"},
            {**base, "id": "pack", "url": "https://pack.example/x", "archive": "data", "optional": True,
             "license_file": {"path": "LICENSE", "sha256": hashlib.sha256(LICENSE).hexdigest()}},
            {**base, "id": "slow", "url": "https://slow.example/{path}", "optional": True, "every_days": 7},
        ]}
        self.lists = {"format": 1, "lists": [
            {"id": "alpha", "kind": "service", "names": [{"source": "main", "path": "alpha.lst", "as": "names"}, {"source": "pack", "path": "alpha", "as": "v2fly"}],
             "subnets": [{"source": "slow", "path": "alpha.net", "as": "cidr4"}]},
            {"id": "beta", "kind": "service", "names": [{"source": "main", "path": "beta.lst", "as": "names"}], "subnets": []},
            {"id": "common", "kind": "community", "names": [{"source": "main", "path": "common.lst", "as": "names"}], "subnets": []},
        ]}
        self.guards = {"zones": ["com.ru"], "never": ["ads.example"], "host": {"cdn.example": ["^shared"]}, "giants": ["giant.example"],
                       "russian_zones": ["ru"], "russian": ["bank.example"],
                       "russian_live": [{"source": "pack", "path": "ru", "as": "v2fly-tree"}], "together": {"both.example": ["alpha", "beta"]}}
        self.additions = "alpha\tdomain\talpha.example\town\n"
        self.pack = {"LICENSE": LICENSE, "data/alpha": "alpha-app.example\nfull:www.alpha-tv.example\n", "data/ru": "include:shops\n", "data/shops": "shop.example\n"}
        self.web = {("main", "alpha.lst"): lines("alpha.example", "alpha-cdn.example"), ("main", "beta.lst"): lines("beta.example", "beta-cdn.example"),
                    ("main", "common.lst"): lines("news.example", "wiki.example", "books.example", "films.example"),
                    ("slow", "alpha.net"): lines("198.51.100.0/25")}
        self.asked, self.log = [], []

    def fetch(self, source, path):
        self.asked.append((source, path))
        if source == "pack" and (source, path) not in self.web:
            return archive(self.pack)
        got = self.web.get((source, path), SourceProblem("http-404"))
        if isinstance(got, Exception):
            raise got
        return got

    def write_data(self):
        for name, value in (("sources", self.sources), ("lists", self.lists), ("guards", self.guards)):
            (self.root / "data" / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
        (self.root / "data" / "additions.tsv").write_text(self.additions, encoding="utf-8")

    def build(self, now=T0, status=True, **more):
        self.write_data()
        self.log.clear()
        return B.build(self.root, self.out, self.fetch, now, log=self.log.append, status=self.status if status else None, **more)

    def names(self, file):
        return (self.out / file).read_text().split()

    def manifest(self):
        return json.loads((self.out / "manifest.json").read_text())

    def check(self):
        return json.loads((self.status / "last_check.json").read_text(encoding="utf-8"))

    def everything(self):
        return {f.name: f.read_bytes() for f in self.out.iterdir()}
