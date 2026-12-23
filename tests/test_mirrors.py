import contextlib
import io
import json
import unittest
from unittest import mock

from helper import B, DAY, HOUR, Repo, SourceProblem, T0, archive, lines
import mirrors
import report_issue
import state


class Mirrors(Repo):
    def setUp(self):
        super().setUp()
        self.build()
        (self.out / "manifest.json.sig").write_bytes(b"signature one\n")
        self.served = {base + f.name: f.read_bytes() for base in mirrors.MIRRORS.values() for f in self.out.iterdir()}

    def get(self, url):
        if url not in self.served:
            raise SourceProblem("http-404")
        return self.served[url]

    def look(self, now):
        return mirrors.check(self.get, self.out, now)

    def drop(self, name):
        for url in [u for u in self.served if u.startswith(mirrors.MIRRORS[name])]:
            del self.served[url]

    def test_all_three_are_well(self):
        self.assertEqual(self.look(T0 + 3 * DAY), {})

    def test_a_release_that_was_never_published(self):
        self.drop("release")
        self.assertEqual(self.look(T0 + HOUR), {"mirror:release": ["http-404"]})

    def test_a_mirror_may_be_late_for_a_day_and_not_longer(self):
        old = dict(self.served)
        self.web["main", "beta.lst"] = b"beta.example\nbeta-cdn.example\nbeta-new.example\n"
        self.build(T0 + DAY)
        (self.out / "manifest.json.sig").write_bytes(b"signature two\n")
        self.served = {base + f.name: f.read_bytes() for base in mirrors.MIRRORS.values() for f in self.out.iterdir()}
        self.served.update({u: b for u, b in old.items() if u.startswith(mirrors.MIRRORS["jsdelivr"])})
        self.assertEqual(self.look(T0 + DAY + 12 * HOUR), {})
        self.assertEqual(self.look(T0 + 3 * DAY), {"mirror:jsdelivr": ["stays at the build of 2026-12-01T12:00:00Z"]})

    def test_a_list_or_a_signature_of_another_build(self):
        for url in self.served:
            if url.startswith(mirrors.MIRRORS["github"]) and url.endswith((".domains", ".subnets4")):
                self.served[url] = b"other.example\n"
        self.served[mirrors.MIRRORS["release"] + "manifest.json.sig"] = b"signature nought\n"
        found = self.look(T0 + 3 * DAY)
        self.assertEqual(sorted(found), ["mirror:github", "mirror:release"])
        self.assertIn("differs from the manifest", found["mirror:github"][0])
        self.assertIn("signature", found["mirror:release"][0])

    def test_a_build_made_while_we_were_looking(self):
        newer = {**self.manifest(), "version": "2026-12-05T00:00:00Z", "built_at": "2026-12-05T00:00:00Z"}
        self.served[mirrors.MIRRORS["github"] + "manifest.json"] = json.dumps(newer).encode()
        self.assertEqual(self.look(T0 + 5 * DAY), {})

    def test_a_page_instead_of_the_manifest(self):
        self.served[mirrors.MIRRORS["github"] + "manifest.json"] = b"<html>"
        self.served[mirrors.MIRRORS["release"] + "manifest.json"] = b'{"version": "soon"}'
        self.assertEqual(self.look(T0 + 5 * DAY), {m: ["the manifest is not readable"] for m in ("mirror:github", "mirror:release")})

    def test_a_damaged_manifest_of_our_own_does_not_stop_the_build_that_repairs_it(self):
        for text in (b"{", b"[]", b"{}", b'{"version": 5, "built_at": 5, "files": {}}'):
            (self.out / "manifest.json").write_bytes(text)
            self.assertEqual(self.look(T0 + HOUR), {}, text)
        self.assertEqual(self.build(T0 + HOUR, look=lambda: self.look(T0 + HOUR)), 0)
        self.assertEqual(self.manifest()["version"], "2026-12-01T13:00:00Z")

    def test_a_broken_mirror_is_a_trouble_and_stops_nothing(self):
        self.drop("release")
        self.assertEqual(self.build(T0 + 2 * HOUR, look=lambda: self.look(T0 + 2 * HOUR)), 0)
        self.assertEqual(self.check()["problems"], [{"source": "mirror:release", "since": "2026-12-01T14:00:00Z", "what": ["http-404"]}])


class ListsThatChangeEveryDay(Repo):
    """The whole program, run after run, as the workflow starts it: only the network is made up."""

    def setUp(self):
        super().setUp()
        self.served, self.count = {}, 0
        self.run_at(T0, new=False)
        self.serve(*mirrors.MIRRORS)

    def get(self, url):
        if url not in self.served:
            raise SourceProblem("http-404")
        return self.served[url]

    def serve(self, *names):
        """These mirrors hold what the repository holds now."""
        for name in names:
            self.served.update({mirrors.MIRRORS[name] + f.name: f.read_bytes() for f in self.out.iterdir()})

    def run_at(self, now, new=True):
        if new:
            self.count += 1
            self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", f"beta{self.count}.example")
        self.write_data()
        for (source, path), body in {**self.web, ("pack", "archive.tar.gz"): archive(self.pack)}.items():
            file = self.root / "snapshot" / source / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(body)
        with mock.patch.object(B, "get_url", self.get), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(B.main(["--root", str(self.root), "--from-dir", str(self.root / "snapshot"), "--now", state.stamp(now), "--mirrors"]), B.EXIT_OK)
        (self.out / "manifest.json.sig").write_bytes(f"signature of {self.manifest()['version']}\n".encode())
        return self.check()["problems"] if new or self.served else []

    def test_a_release_that_stopped_is_found_though_our_own_build_is_always_young(self):
        found = {}
        for day in range(1, 7):
            found[day] = self.run_at(T0 + day * DAY)
            self.serve("github", "jsdelivr")
        self.assertEqual((found[1], found[2]), ([], []))                    # the build of the first day is out for a day only
        trouble = [{"source": "mirror:release", "since": "2026-12-04T12:00:00Z", "what": ["stays at the build of 2026-12-01T12:00:00Z"]}]
        for day in range(3, 7):
            self.assertEqual(found[day], trouble, day)                      # and the day it began stays, so the issue comes
        self.assertEqual([row[0] for row in report_issue.old_problems(self.check(), T0 + 6 * DAY)], ["mirror:release"])

    def test_a_mirror_that_only_comes_a_little_later_is_well(self):
        for run in range(1, 20):
            self.assertEqual(self.run_at(T0 + run * 6 * HOUR), [], run)
            self.serve("github", "release")
            if run % 3 == 0:
                self.serve("jsdelivr")

    def test_after_a_long_quiet_a_mirror_gets_its_time_too(self):
        self.assertEqual(self.run_at(T0 + 10 * DAY), [])
        self.assertEqual(self.run_at(T0 + 10 * DAY + 6 * HOUR), [])         # the mirrors hold a build of ten days ago, the new one is out for six hours
        self.assertEqual(len(self.run_at(T0 + 12 * DAY)), 3)

    def test_the_last_builds_are_remembered_and_no_more(self):
        self.assertEqual(self.check()["builds"], ["2026-12-01T12:00:00Z"])
        for run in range(1, state.BUILDS + 5):
            self.run_at(T0 + run * HOUR)
        self.assertEqual(len(self.check()["builds"]), state.BUILDS)
        self.assertEqual(self.check()["builds"][-1], self.manifest()["version"])

    def test_a_check_without_the_builds_or_with_nonsense_in_them(self):
        self.assertEqual(state.builds_of({"lists_version": "2026-12-01T12:00:00Z"}), ["2026-12-01T12:00:00Z"])
        self.assertEqual(state.builds_of({"builds": ["x", 5, None], "lists_version": None}), [])
        self.assertEqual(state.builds_of(None), [])


if __name__ == "__main__":
    unittest.main()
