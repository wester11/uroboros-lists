"""Do the lists that lie in lists/ now keep the rules of data/guards.json? By hand, after a rule was changed:

    python3 -m unittest discover -s tests -p "check_*.py"

Not one of the tests of the workflow on purpose: a new rule and yesterday's lists may well disagree, and a red test would then stop the very
build that brings the lists in line with the rule."""

import os
from pathlib import Path
import unittest

from helper import B, ROOT
import guards

LISTS = Path(os.environ.get("LISTS_DIR", ROOT / "lists"))            # another folder: the result of a trial build


class Published(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = B.load_config(ROOT)

    def test_every_published_name_passes(self):
        for ident in self.config.ids():
            path = LISTS / f"{ident}.domains"
            if path.is_file():
                bad = [n for n in path.read_text().split() if self.config.guards.refuse(n, self.config.entry(ident))]
                self.assertEqual(bad, [], ident)

    def test_a_name_of_two_services_is_a_rule(self):
        owners = {}
        for ident in self.config.ids():
            path = LISTS / f"{ident}.domains"
            if self.config.entry(ident)["kind"] == "service" and path.is_file():
                for name in path.read_text().split():
                    owners.setdefault(name, set()).add(ident)
        for name, lists in owners.items():
            for above in guards.suffixes(name):
                both = lists | owners.get(above, set())
                self.assertTrue(above not in owners or len(both) == 1 or self.config.guards.may_share(above, both), f"{name}: {sorted(both)}")

    def test_no_service_has_more_names_than_a_router_can_check(self):
        for ident in self.config.ids():
            path = LISTS / f"{ident}.domains"
            if self.config.entry(ident)["kind"] == "service" and path.is_file():
                self.assertLessEqual(len(path.read_text().split()), B.MAX_SERVICE_NAMES, ident)


if __name__ == "__main__":
    unittest.main()
