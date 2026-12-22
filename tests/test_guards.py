import json
import unittest

from helper import B, ROOT
import guards
import readers

SERVICE, COMMON = {"kind": "service"}, {"kind": "community"}


class Rules(unittest.TestCase):
    def setUp(self):
        self.g = guards.load(ROOT / "data" / "guards.json")

    def refused(self, name, entry=SERVICE):
        return self.g.refuse(name, entry)

    def test_a_whole_zone(self):
        for name in ("co.uk", "com.ru", "com.tr", "net.ua", "eu.org"):
            self.assertEqual(self.refused(name, COMMON), "zone", name)

    def test_the_root_of_a_company(self):
        for name in ("google.com", "microsoft.com", "apple.com", "amazon.com", "yahoo.com"):
            self.assertEqual(self.refused(name, COMMON), "giant", name)

    def test_networks_that_everybody_uses(self):
        for name in ("cloudfront.net", "akamaized.net", "fastly.net", "amazonaws.com", "windows.net", "googleapis.com", "cloudflare.net", "doubleclick.net",
                     "googletagmanager.com", "l-msedge.net", "l-0005.l-msedge.net"):
            self.assertEqual(self.refused(name, COMMON), "shared", name)

    def test_the_host_of_a_customer_needs_a_word_in_the_list(self):
        name = "audio-example.akamaized.net"
        self.assertEqual(self.refused(name), "shared")
        self.assertIsNone(self.refused(name, {**SERVICE, "allow": [name]}))
        self.assertIsNone(self.refused(name, {**SERVICE, "allow": [".akamaized.net"]}))
        self.assertIsNone(self.refused(name, COMMON))
        self.assertEqual(self.refused("akamaized.net", {**SERVICE, "allow": [".akamaized.net"]}), "shared")

    def test_russian_banks_shops_and_state_services(self):
        for name in ("sberbank.ru", "online.sberbank.ru", "gosuslugi.ru", "www.gosuslugi.ru", "ozon.ru", "wildberries.ru", "yandex.net", "vk.com"):
            self.assertEqual(self.refused(name, COMMON), "russian", name)
        self.assertEqual(self.refused("service.ru"), "russian")
        self.assertIsNone(self.refused("news.ru", COMMON))
        self.assertIsNone(self.refused("sberbank.ru", {**COMMON, "russian_ok": True}))

    def test_fresh_russian_names_never_make_a_zone_russian(self):
        self.g.add_russian(["newbank.example", "ru", "com.ru"])
        self.assertEqual(self.refused("www.newbank.example", COMMON), "russian")
        self.assertIsNone(self.refused("news.ru", COMMON))
        self.assertEqual(self.refused("com.ru", COMMON), "zone")

    def test_an_ordinary_name(self):
        self.assertIsNone(self.refused("discord.com"))
        self.assertIsNone(self.refused("notgoogle.com"))


class OurDefinitions(unittest.TestCase):
    """The real data/: it loads, and no list that the routers have today breaks a rule."""

    @classmethod
    def setUpClass(cls):
        cls.config = B.load_config(ROOT)

    def test_the_lists_the_routers_know(self):
        self.assertEqual(len(self.config.ids()), 67)

    def test_every_published_name_passes(self):
        for ident in self.config.ids():
            path = ROOT / "lists" / f"{ident}.domains"
            if path.is_file():
                bad = [n for n in path.read_text().split() if self.config.guards.refuse(n, self.config.entry(ident))]
                self.assertEqual(bad, [], ident)

    def test_a_name_of_two_services_is_a_rule(self):
        owners = {}
        for ident in self.config.ids():
            path = ROOT / "lists" / f"{ident}.domains"
            if self.config.entry(ident)["kind"] == "service" and path.is_file():
                for name in path.read_text().split():
                    owners.setdefault(name, set()).add(ident)
        for name, lists in owners.items():
            for above in guards.suffixes(name):
                both = lists | owners.get(above, set())
                self.assertTrue(above not in owners or len(both) == 1 or self.config.guards.may_share(above, both), f"{name}: {sorted(both)}")

    def test_no_service_has_more_names_than_a_router_can_check(self):
        for ident in self.config.ids():
            path = ROOT / "lists" / f"{ident}.domains"
            if self.config.entry(ident)["kind"] == "service" and path.is_file():
                self.assertLessEqual(len(path.read_text().split()), B.MAX_SERVICE_NAMES, ident)

    def test_every_source_says_its_licence_and_has_its_text(self):
        for s in json.loads((ROOT / "data" / "sources.json").read_text(encoding="utf-8"))["fetched"]:
            self.assertTrue(s["license"] and s["homepage"].startswith("https://"), s["id"])
            if "license_file" in s and "MIT" in s["license"]:
                import hashlib
                import re
                text = ROOT / re.search(r"licenses/[a-z0-9.-]+\.txt", s["license"]).group(0)
                self.assertEqual(hashlib.sha256(text.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), s["license_file"]["sha256"], s["id"])

    def test_the_kinds_are_known(self):
        for (source, label), item in self.config.inputs().items():
            self.assertIn(item["as"], readers.NAME_KINDS + readers.NET_KINDS, label)


if __name__ == "__main__":
    unittest.main()
