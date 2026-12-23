import unittest

from helper import B, DAY, HOUR, LICENSE, Repo, SourceProblem, T0, lines

DOWN = SourceProblem("http-503")


class FirstBuild(Repo):
    def test_the_sources_of_a_list_are_put_together(self):
        self.assertEqual(self.build(), B.EXIT_OK)
        self.assertEqual(self.names("alpha.domains"), ["alpha-app.example", "alpha-cdn.example", "alpha.example", "www.alpha-tv.example"])
        self.assertEqual(self.names("alpha.subnets4"), ["198.51.100.0/25"])
        self.assertEqual(self.manifest()["version"], "2026-12-01T12:00:00Z")
        self.assertEqual(self.manifest()["files"]["beta.domains"]["lines"], 2)
        self.assertFalse((self.out / "beta.subnets4").exists())

    def test_the_guards_stand_before_every_name_of_a_source(self):
        self.web["main", "alpha.lst"] = lines("alpha.example", "com.ru", "ads.example", "giant.example", "bank.example", "pay.shop.example", "site.ru", "printer.lan")
        self.assertEqual(self.build(), B.EXIT_OK)
        self.assertEqual(self.names("alpha.domains"), ["alpha-app.example", "alpha.example", "www.alpha-tv.example"])
        for name in ("com.ru", "ads.example", "giant.example", "bank.example", "pay.shop.example", "site.ru", "printer.lan"):
            self.assertTrue(any(name in row for row in self.log), name)

    def test_our_own_row_may_not_break_a_rule_either(self):
        self.additions += "alpha\tdomain\tbank.example\town\n"
        self.assertEqual(self.build(), B.EXIT_CONFIG)
        self.assertFalse(self.out.exists())

    def test_without_a_source_and_without_a_previous_list_nothing_is_written(self):
        self.web["main", "beta.lst"] = DOWN
        self.assertEqual(self.build(), B.EXIT_MISSING)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.status.exists())


class BrokenSource(Repo):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.build(), B.EXIT_OK)
        self.before = self.everything()

    def test_its_last_good_copy_is_used_and_the_run_is_green(self):
        self.web["main", "alpha.lst"] = DOWN
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.check()["problems"], [{"source": "main", "since": "2026-12-01T13:00:00Z", "what": ["alpha.lst: http-503"]}])
        self.assertTrue(any(row.startswith("WARNING main") for row in self.log))

    def test_the_other_sources_of_the_same_list_stay_fresh(self):
        self.web["main", "alpha.lst"] = DOWN
        self.pack["data/alpha"] += "alpha-new.example\n"
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.names("alpha.domains"), ["alpha-app.example", "alpha-cdn.example", "alpha-new.example", "alpha.example", "www.alpha-tv.example"])

    def test_the_day_it_broke_is_remembered_until_it_is_well(self):
        self.web["main", "alpha.lst"] = DOWN
        for hours in (1, 7, 30, 60):
            self.build(T0 + hours * HOUR)
            self.assertEqual(self.check()["problems"][0]["since"], "2026-12-01T13:00:00Z")
        self.web["main", "alpha.lst"] = lines("alpha.example", "alpha-cdn.example")
        self.build(T0 + 66 * HOUR)
        self.assertEqual(self.check()["problems"], [])

    def test_a_list_that_is_suddenly_half_as_long(self):
        self.web["main", "common.lst"] = lines("news.example")
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.check()["problems"][0]["what"], ["common.lst: shrunk 4 -> 1"])

    def test_a_list_that_is_suddenly_many_times_longer(self):
        self.web["main", "common.lst"] = lines(*(f"n{i}.example" for i in range(200)))
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.check()["problems"][0]["what"], ["common.lst: grown 4 -> 200"])

    def test_networks_are_counted_by_addresses(self):
        self.web["slow", "alpha.net"] = lines("198.51.100.0/22")
        self.assertEqual(self.build(T0 + 8 * DAY), B.EXIT_OK)
        self.assertEqual(self.names("alpha.subnets4"), ["198.51.100.0/25"])

    def test_a_person_may_believe_the_sudden_change(self):
        self.web["main", "common.lst"] = lines("news.example")
        self.assertEqual(self.build(T0 + HOUR, accept=["main"]), B.EXIT_OK)
        self.assertEqual(self.names("common.domains"), ["news.example"])
        self.assertEqual(self.check()["problems"], [])

    def test_a_page_instead_of_the_list(self):
        self.web["main", "common.lst"] = b"<!DOCTYPE html><title>Sorry</title>"
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.everything(), self.before)

    def test_another_licence_stops_the_source(self):
        self.pack["LICENSE"] = b"Pay me\n"
        self.pack["data/alpha"] += "alpha-new.example\n"
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.check()["problems"][0]["source"], "pack")
        self.assertIn("license-changed", self.check()["problems"][0]["what"][0])
        self.pack["LICENSE"] = LICENSE.replace(b"\n", b"\r\n")
        self.build(T0 + 2 * HOUR)
        self.assertIn("alpha-new.example", self.names("alpha.domains"))

    def test_the_names_of_the_guard_come_from_the_copy_too(self):
        self.web["pack", "archive.tar.gz"] = DOWN
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", "shop.example")
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.names("beta.domains"), ["beta-cdn.example", "beta.example"])

    def test_without_a_copy_the_previous_file_stays(self):
        self.web["main", "beta.lst"] = DOWN
        self.assertEqual(self.build(T0 + HOUR, status=False), B.EXIT_OK)
        self.assertEqual((self.out / "beta.domains").read_bytes(), self.before["beta.domains"])
        self.assertEqual(self.manifest()["kept"][0]["file"], "beta.domains")

    def test_no_source_answers(self):
        for key in list(self.web):
            self.web[key] = DOWN
        self.web["pack", "archive.tar.gz"] = DOWN
        self.assertEqual(self.build(T0 + HOUR, status=False), B.EXIT_OUTAGE)             # no copies either: not one byte changes
        self.assertEqual(self.everything(), self.before)
        for hours in (1, 7, 60):
            self.assertEqual(self.build(T0 + hours * HOUR), B.EXIT_OUTAGE)
        self.assertEqual(self.everything(), self.before)
        self.assertEqual(self.check()["checked_at"], "2026-12-01T12:00:00Z")          # the last success, not the last try
        self.assertEqual([p["source"] for p in self.check()["problems"]], ["main", "pack", "slow"])


class NothingNew(Repo):
    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "data" not in p.parts}

    def test_a_check_of_the_same_day_writes_nothing(self):
        self.build()
        before = self.files()
        self.assertEqual(self.build(T0 + 6 * HOUR), B.EXIT_OK)
        self.assertEqual(self.files(), before)

    def test_the_sign_of_life_is_renewed_once_a_day_and_the_routers_download_nothing(self):
        self.build()
        before = self.everything()
        self.build(T0 + DAY)
        self.assertEqual(self.everything(), before)                                   # the manifest too: the signature stays right
        self.assertEqual(self.check()["checked_at"], "2026-12-02T12:00:00Z")
        self.assertEqual(self.check()["lists_version"], "2026-12-01T12:00:00Z")

    def test_a_source_that_moves_every_day_is_taken_once_a_week(self):
        self.build()
        self.web["slow", "alpha.net"] = lines("198.51.100.0/25", "203.0.113.0/27")
        self.build(T0 + 6 * DAY)
        self.assertEqual(self.names("alpha.subnets4"), ["198.51.100.0/25"])
        self.build(T0 + 7 * DAY)
        self.assertEqual(self.names("alpha.subnets4"), ["198.51.100.0/25", "203.0.113.0/27"])


class WhoseName(Repo):
    def test_a_name_of_two_services_stays_with_the_one_that_had_it(self):
        self.build()
        self.web["main", "alpha.lst"] = lines("alpha.example", "alpha-cdn.example", "beta-cdn.example")
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertNotIn("beta-cdn.example", self.names("alpha.domains"))
        self.assertIn("beta-cdn.example", self.names("beta.domains"))
        self.assertEqual(self.manifest()["warnings"], ["beta-cdn.example left out of alpha: it belongs to beta"])

    def test_a_name_below_a_name_of_another_service(self):
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", "video.alpha.example")
        self.build()
        self.assertEqual(self.names("beta.domains"), ["beta-cdn.example", "beta.example"])

    def test_a_rule_written_by_hand_lets_both_have_it(self):
        self.web["main", "alpha.lst"] = lines("alpha.example", "both.example")
        self.web["main", "beta.lst"] = lines("beta.example", "both.example")
        self.build()
        self.assertIn("both.example", self.names("alpha.domains"))
        self.assertIn("both.example", self.names("beta.domains"))

    def test_of_a_mixed_list_only_what_nobody_else_has(self):
        self.lists["lists"][2]["names"].append({"source": "main", "path": "mixed.lst", "as": "names", "rest": True})
        self.web["main", "mixed.lst"] = lines("www.alpha.example", "beta.example", "example.net", "maps.example")
        self.web["main", "beta.lst"] = lines("beta.example", "app.example.net")
        self.build()
        self.assertEqual(self.names("common.domains"), ["books.example", "films.example", "maps.example", "news.example", "wiki.example"])


class Limits(Repo):
    def test_more_names_than_a_router_can_check(self):
        many = [f"a{i:02}.example" for i in range(B.MAX_SERVICE_NAMES)]
        self.build()
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", *many)
        self.assertEqual(self.build(T0 + HOUR, accept=["main"]), B.EXIT_OK)
        full = self.names("beta.domains")
        self.assertEqual(full, sorted(["beta.example", "beta-cdn.example", *many[:-2]]))               # what routers have stays, the rest is filled up
        self.assertEqual(self.manifest()["kept"], [])
        self.assertEqual(self.check()["problems"], [{"source": "lists", "since": "2026-12-01T13:00:00Z", "what": [
            "beta.domains: too many names, a router checks 64 of one service; left out 2: a62.example a63.example"]}])
        self.web["main", "beta.lst"] = lines("beta.example", "a-first.example", *many)
        self.build(T0 + 2 * HOUR)
        self.assertEqual(self.names("beta.domains"), sorted({*full, "a-first.example"} - {"beta-cdn.example"}))      # a full list still loses and gains
        self.web["main", "beta.lst"] = lines("beta.example", *many[:40])
        self.build(T0 + 3 * HOUR)
        self.assertEqual(self.check()["problems"], [])

    def test_of_too_many_names_the_ones_we_need_stay(self):
        self.web["main", "beta.lst"] = lines("beta.example", "www.video.beta-long.example", "zoo.example")
        self.build()
        self.additions += "beta\tdomain\town.zebra.example\town\n"
        self.web["main", "beta.lst"] = lines("beta.example", "beta-long.example", "www.zoo.example", *(f"a{i}.example" for i in range(B.MAX_SERVICE_NAMES)))
        self.build(T0 + HOUR, accept=["main"])
        self.assertEqual(len(self.names("beta.domains")), B.MAX_SERVICE_NAMES)
        for name in ("own.zebra.example", "beta-long.example", "www.zoo.example"):     # our own row, a wider and a narrower name of what was there
            self.assertIn(name, self.names("beta.domains"))

    def test_a_common_list_may_be_long(self):
        self.build()
        self.web["main", "common.lst"] = lines(*(f"n{i}.example" for i in range(200)))
        self.build(T0 + HOUR, accept=["main"])
        self.assertEqual(len(self.names("common.domains")), 200)

    def test_an_address_that_must_be_covered(self):
        self.lists["lists"][0]["must_cover"] = ["198.51.100.7/32"]
        self.build()
        self.web["slow", "alpha.net"] = lines("203.0.113.0/25")
        self.assertEqual(self.build(T0 + 8 * DAY), B.EXIT_OK)
        self.assertEqual(self.names("alpha.subnets4"), ["198.51.100.0/25"])
        self.assertIn("invariant", self.check()["problems"][0]["what"][0])

    def test_a_set_that_is_too_big_is_not_published(self):
        self.build()
        before, old = self.everything(), B.MAX_TOTAL_BYTES
        self.addCleanup(setattr, B, "MAX_TOTAL_BYTES", old)
        B.MAX_TOTAL_BYTES = 100
        self.web["main", "common.lst"] = lines("news.example", "wiki.example", "books.example", "films.example", "maps.example")
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_MISSING)
        self.assertEqual(self.everything(), before)


class TheOldStatusOfASource(Repo):
    def test_a_damaged_copy_is_not_believed(self):
        self.build()
        for path in (self.status / "sources").rglob("*.txt"):
            path.write_bytes(b"\xff\xfe broken")
        (self.status / "last_check.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.build(T0 + HOUR), B.EXIT_OK)
        self.assertEqual(self.check()["checked_at"], "2026-12-01T13:00:00Z")

    def test_a_copy_nobody_needs_goes(self):
        self.build()
        self.lists["lists"][1]["names"] = [{"source": "main", "path": "beta2.lst", "as": "names"}]
        self.web["main", "beta2.lst"] = lines("beta.example", "beta-cdn.example", "beta-two.example")
        self.build(T0 + HOUR)
        self.assertEqual(sorted(p.name for p in (self.status / "sources" / "main").iterdir()), ["alpha.lst.txt", "beta2.lst.txt", "common.lst.txt"])


if __name__ == "__main__":
    unittest.main()
