import json
import unittest

from fake_github import FakeGitHub
from helper import HOUR, ROOT, Repo, T0, lines
import github_api
import publish_release as P

COPYRIGHT = {"v2fly/domain-list-community": "Copyright (c) 2018-2019 V2Ray", "1andrevich/Re-filter-lists": "Copyright (c) 2024 Andrevich"}


class Release(Repo):
    def setUp(self):
        super().setUp()
        self.hub, self.said = FakeGitHub(), []
        self.make(T0)

    def make(self, now):
        self.assertEqual(self.build(now), 0)
        (self.out / "manifest.json.sig").write_bytes(f"signature of {now}\n".encode())

    def publish(self):
        self.hub.calls.clear()
        return P.publish(self.hub.client(), P.wanted(self.out), log=self.said.append)

    def test_the_first_time_a_release_is_made_and_it_is_the_latest(self):
        self.publish()
        self.assertEqual(self.hub.files(), self.everything())
        release = self.hub.releases[0]
        self.assertEqual((release["tag_name"], release["draft"], release["prerelease"], release["make_latest"]), ("lists", False, False, "true"))

    def test_the_next_run_with_the_same_lists_changes_nothing(self):
        self.publish()
        self.assertEqual(self.publish(), [])
        self.assertEqual(self.hub.writes(), [])
        self.assertEqual(len(self.hub.calls), 3)

    def test_only_what_differs_is_replaced_and_there_is_still_one_release(self):
        self.publish()
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", "beta-new.example")
        self.make(T0 + HOUR)
        self.assertEqual(self.publish(), ["beta.domains", "manifest.json.sig", "manifest.json"])
        self.assertEqual(self.hub.files(), self.everything())
        self.assertEqual(len(self.hub.releases), 1)

    def test_everything_is_uploaded_before_the_first_file_is_replaced(self):
        self.publish()
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example", "beta-new.example")
        self.make(T0 + HOUR)
        self.publish()
        kinds = [c[0] for c in self.hub.writes()]
        self.assertEqual(kinds, ["POST"] * 3 + ["DELETE", "PATCH"] * 3)
        self.assertEqual(json.loads(self.hub.writes()[-1][3])["name"], "manifest.json")

    def test_a_run_that_broke_off_in_the_middle_is_put_right_by_the_next(self):
        self.publish()
        broken = 0
        for good_calls in range(12):
            self.web["main", "beta.lst"] += f"beta{good_calls}.example\n".encode()
            self.make(T0 + (good_calls + 1) * HOUR)
            self.hub.refuse = [None] * good_calls + [(400, {}, b"{}")]
            try:
                self.publish()
            except github_api.ApiError:
                broken += 1
            self.hub.refuse = []
            self.publish()
            self.assertEqual(self.hub.files(), self.everything(), good_calls)
        self.assertGreaterEqual(broken, 11)

    def test_the_very_first_time_may_break_off_too(self):
        self.publish()
        for good_calls in range(len(self.hub.calls)):
            self.hub.releases = []
            self.hub.refuse = [None] * good_calls + [(400, {}, b"{}")]
            with self.assertRaises(github_api.ApiError):
                self.publish()
            self.assertTrue(all(r["draft"] for r in self.hub.releases))                # half a release is never shown to a router
            self.hub.refuse = []
            self.publish()
            self.assertEqual(self.hub.files(), self.everything(), good_calls)
            self.assertEqual((len(self.hub.releases), self.hub.releases[0]["draft"]), (1, False))

    def test_a_list_that_is_no_more_goes_and_a_damaged_file_is_replaced(self):
        self.publish()
        self.hub.releases[0]["assets"].append({"id": 7, "name": "old.domains", "state": "uploaded", "size": 1, "data": b"x", "digest": "sha256:0"})
        self.hub.releases[0]["assets"][0].update(data=b"broken", digest="sha256:1")
        self.publish()
        self.assertEqual(self.hub.files(), self.everything())

    def test_a_release_that_somebody_hid_is_the_latest_again(self):
        self.publish()
        self.hub.releases[0].update(prerelease=True)
        self.publish()
        self.assertFalse(self.hub.releases[0]["prerelease"])

    def test_github_may_answer_an_upload_before_it_counted_the_digest(self):
        self.assertTrue(P.arrived({"state": "uploaded", "digest": None, "size": 3}, b"abc"))
        self.assertFalse(P.arrived({"state": "uploaded", "digest": None, "size": 2}, b"abc"))
        self.assertFalse(P.arrived({"state": "uploaded", "digest": "sha256:0", "size": 3}, b"abc"))
        self.assertFalse(P.is_same({"state": "uploaded", "digest": None, "size": 3}, b"abc"))

    def test_an_immutable_release_is_said_in_plain_words(self):
        self.publish()
        self.hub.releases[0]["immutable"] = True
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.publish()

    def test_the_licences_that_ask_for_it_go_along_with_the_lists(self):
        self.publish()
        text = self.hub.releases[0]["body"]
        for s in json.loads((ROOT / "data" / "sources.json").read_text(encoding="utf-8"))["fetched"]:
            if s["license"].startswith("MIT"):
                self.assertIn(COPYRIGHT[s["title"]], text)
                self.assertIn(s["homepage"], text)
        self.assertEqual(text.count("The above copyright notice and this permission notice shall be included in all"), len(COPYRIGHT))
        self.assertIn("SOURCES.md", text)

    def test_the_text_of_a_release_that_is_there_already_is_renewed(self):
        self.publish()
        right, self.hub.releases[0]["body"] = self.hub.releases[0]["body"], "old words"
        self.assertEqual(self.publish(), [])
        self.assertEqual(self.hub.releases[0]["body"], right)
        self.assertEqual([c[0] for c in self.hub.writes()], ["PATCH"])
        self.hub.releases[0]["body"] = right.replace("\n", "\r\n").strip()             # as GitHub may give it back
        self.publish()
        self.assertEqual(self.hub.writes(), [])

    def test_a_file_that_is_not_the_one_of_the_manifest_goes_nowhere(self):
        (self.out / "beta.domains").write_bytes(b"other.example\n")
        with self.assertRaisesRegex(ValueError, "beta.domains"):
            P.wanted(self.out)


class Calls(unittest.TestCase):
    def setUp(self):
        self.hub = FakeGitHub()

    def test_a_short_limit_is_waited_out(self):
        self.hub.refuse = [(403, {"Retry-After": "7"}, b"{}"), (429, {}, b"{}"), (502, {}, b"")]
        self.assertEqual(self.hub.client().pages("/releases"), [])
        self.assertEqual(self.hub.slept, [7, 60, 3])

    def test_a_long_limit_is_left_to_the_next_run(self):
        self.hub.refuse = [(403, {"Retry-After": "3600"}, b'{"message":"limit"}')]
        with self.assertRaisesRegex(github_api.ApiError, "403 limit"):
            self.hub.client().pages("/releases")
        self.assertEqual(self.hub.slept, [])

    def test_a_request_that_makes_something_is_not_sent_twice(self):
        self.hub.refuse = [OSError("gone")]
        with self.assertRaises(github_api.ApiError):
            self.hub.client().call("POST", "/releases", {})
        self.assertEqual(len(self.hub.calls), 1)

    def test_every_page_is_read(self):
        self.hub.releases = [{"id": i} for i in range(230)]
        self.assertEqual(len(self.hub.client().pages("/releases")), 230)

    def test_the_key_of_the_job_goes_to_github_only(self):
        self.assertIsNone(github_api.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example/"))

    def test_without_a_key_or_a_right_repository_nothing_is_asked(self):
        for repository, word in (("owner/lists", ""), ("", "x"), ("owner/lists/more", "x")):
            with self.assertRaises(ValueError):
                github_api.GitHub(repository, word)


if __name__ == "__main__":
    unittest.main()
