import unittest

from fake_github import FakeGitHub
from helper import DAY, HOUR, Repo, SourceProblem, T0, lines
import report_issue as R
import state


class Issue(Repo):
    def setUp(self):
        super().setUp()
        self.hub = FakeGitHub()

    def run_at(self, now):
        """One run of the workflow: the build, then the look at what has been broken for long."""
        self.build(now)
        R.report(self.hub.client(), R.old_problems(state.read_check(self.status / "last_check.json"), now), log=self.log.append)

    def test_one_issue_after_two_days_and_closed_when_the_source_is_back(self):
        self.run_at(T0)
        self.web["main", "beta.lst"] = SourceProblem("http-404")
        for hours in range(6, 60, 6):
            self.run_at(T0 + hours * HOUR)
        self.assertEqual(self.hub.issues, [])
        for hours in range(60, 120, 6):
            self.run_at(T0 + hours * HOUR)
        self.assertEqual(len(self.hub.issues), 1)
        self.assertEqual(self.hub.issues[0]["state"], "open")
        self.assertIn("beta.lst: http-404", self.hub.issues[0]["body"])
        self.assertIn("2026-12-01T18:00:00Z", self.hub.issues[0]["body"])
        self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example")
        self.run_at(T0 + 120 * HOUR)
        self.run_at(T0 + 126 * HOUR)
        self.assertEqual((len(self.hub.issues), self.hub.issues[0]["state"], len(self.hub.issues[0]["comments"])), (1, "closed", 1))

    def test_nobody_is_notified_again_while_it_stays_broken(self):
        self.run_at(T0)
        self.web["main", "beta.lst"] = SourceProblem("http-404")
        for day in range(1, 6):
            self.run_at(T0 + day * DAY)
        self.assertEqual(len(self.hub.issues), 1)
        self.hub.calls.clear()
        self.run_at(T0 + 6 * DAY)
        self.assertEqual(self.hub.writes(), [])

    def test_a_second_source_is_written_into_the_same_issue(self):
        self.run_at(T0)
        self.web["main", "beta.lst"] = SourceProblem("http-404")
        for day in range(1, 5):
            self.run_at(T0 + day * DAY)
        self.web["slow", "alpha.net"] = SourceProblem("timeout")
        for day in range(5, 9):
            self.run_at(T0 + day * DAY)
        self.assertEqual(len(self.hub.issues), 1)
        self.assertIn("`slow`", self.hub.issues[0]["body"])

    def test_a_source_that_is_down_for_a_night_makes_no_issue(self):
        self.run_at(T0)
        for day in range(1, 8):
            self.web["main", "beta.lst"] = SourceProblem("timeout")
            self.run_at(T0 + day * DAY)
            self.web["main", "beta.lst"] = lines("beta.example", "beta-cdn.example")
            self.run_at(T0 + day * DAY + 12 * HOUR)
        self.assertEqual(self.hub.issues, [])

    def test_a_check_that_does_not_run_any_more_is_a_trouble_too(self):
        self.build()
        check = state.read_check(self.status / "last_check.json")
        self.assertEqual(R.old_problems(check, T0 + DAY), [])
        self.assertEqual(R.old_problems(check, T0 + 3 * DAY)[0][0], R.CHECKS)

    def test_before_the_first_check_there_is_nothing_to_say(self):
        self.assertEqual(R.old_problems(state.read_check(self.status / "last_check.json"), T0), [])

    def test_the_issue_of_a_stranger_is_left_alone(self):
        self.hub.issues.append({"number": 1, "state": "open", "user": {"login": "someone"}, "labels": [R.LABEL], "comments": [], "body": "help"})
        self.run_at(T0)
        self.assertEqual(self.hub.issues[0]["state"], "open")
        self.assertEqual(self.hub.issues[0]["comments"], [])


if __name__ == "__main__":
    unittest.main()
