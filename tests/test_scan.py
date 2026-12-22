import json
import unittest

from helper import Repo
import scan_publish as S

AT = chr(64)
SECRETS = {                    # put together here, so that this file itself is clean
    "key-block": "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5,
    "proxy-link": "vless:" + "//something-long" + AT + "host.example",
    "credentials-in-url": "https://name:word" + AT + "host.example/",
    "secret-assignment": "pass" + "word = abcdefgh1234",
    "access-token": "gh" + "p_" + "a1" * 18,
    "bare-ip-address": ".".join(("8", "8", "4", "4")),
}


class Scan(Repo):
    def setUp(self):
        super().setUp()
        self.web["slow", "alpha.net"] = b"9.9.9.0/24\n"            # a public network: the ones for documents are not let into a list
        self.assertEqual(self.build(), 0)
        for path in (self.root / "data").iterdir():
            path.unlink()                                          # made-up definitions, they are not looked at here

    def rules(self, deny=""):
        return sorted({f"{where}: {rule}" for where, _, rule in S.scan(self.root, self.out, deny)})

    def test_what_the_builder_wrote_is_clean(self):
        self.assertEqual(self.rules(), [])

    def test_a_secret_anywhere(self):
        for rule, text in SECRETS.items():
            (self.root / "notes.md").write_text(f"see {text}\n", encoding="utf-8")
            self.assertIn(f"notes.md: {rule}", self.rules(), rule)

    def test_a_secret_in_a_copy_of_a_source(self):
        copy = next((self.status / "sources" / "main").iterdir())
        rel = "status/" + copy.relative_to(self.status).as_posix()
        for text in SECRETS.values():
            copy.write_bytes(b"# taken 2026-12-01T12:00:00Z\nok.example\n" + text.encode() + b"\n")
            self.assertTrue(any(row.startswith(rel) for row in self.rules()), text)

    def test_the_status_holds_its_own_files_only(self):
        (self.status / "sources" / "main" / "run.sh").write_text("echo\n")
        (self.status / "sources" / "loose.txt").write_text("# taken 2026-12-01T12:00:00Z\nok.example\n")
        self.assertEqual(self.rules(), ["status/sources/loose.txt: unexpected-file", "status/sources/main/run.sh: unexpected-file"])

    def test_the_sign_of_life_has_its_fields_only(self):
        path = self.status / "last_check.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "host": "x"}))
        self.assertEqual(self.rules(), ["status/last_check.json: bad-check-file"])

    def test_our_own_nodes_may_be_nowhere(self):
        (self.root / "notes.md").write_text("alpha-cdn.example\n")
        self.assertEqual(self.rules("alpha-cdn.example 9.9.9.0/24"), ["alpha.domains: denylist", "alpha.subnets4: denylist", "notes.md: denylist",
                                                                   "status/sources/main/alpha.lst.txt: denylist", "status/sources/slow/alpha.net.txt: denylist"])

    def test_a_list_that_is_not_the_one_of_the_manifest(self):
        (self.out / "beta.domains").write_bytes(b"other.example\n")
        self.assertEqual(self.rules(), ["beta.domains: manifest-does-not-match-file"])


if __name__ == "__main__":
    unittest.main()
