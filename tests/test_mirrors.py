import json
import unittest

from helper import DAY, HOUR, Repo, SourceProblem, T0
import mirrors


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
        self.assertEqual(self.look(T0 + 5 * DAY), {"mirror:github": ["the manifest is not readable"]})

    def test_a_broken_mirror_is_a_trouble_and_stops_nothing(self):
        self.drop("release")
        self.assertEqual(self.build(T0 + 2 * HOUR, look=lambda: self.look(T0 + 2 * HOUR)), 0)
        self.assertEqual(self.check()["problems"], [{"source": "mirror:release", "since": "2026-12-01T14:00:00Z", "what": ["http-404"]}])


if __name__ == "__main__":
    unittest.main()
