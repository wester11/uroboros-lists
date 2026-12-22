"""The rules of the workflow, read from its text (the standard library has no YAML): who may write, who sees the key, what starts it."""

import re
import unittest

from helper import ROOT

FILES = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
TEXT = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
CODE = "\n".join(line.split(" #")[0] if "uses:" not in line else line for line in TEXT.split("\n") if not line.lstrip().startswith("#"))


def blocks(text, indent):
    """{name: text} of the keys at one depth."""
    out, name = {}, None
    for line in text.split("\n"):
        head = re.match(rf" {{{indent}}}([a-z_-]+):", line)
        if head:
            name = head.group(1)
            out[name] = line + "\n"
        elif name and (not line.strip() or line.startswith(" " * (indent + 1))):
            out[name] += line + "\n"
        else:
            name = None
    return out


def rights(text, indent):
    return dict(re.findall(r"^ +([a-z-]+): (read|write)$", blocks(text, indent).get("permissions", ""), re.M))


TOP = blocks(CODE, 0)
JOBS = blocks(TOP["jobs"], 2)


class Workflow(unittest.TestCase):
    def test_it_is_the_only_one(self):
        self.assertEqual([f.name for f in FILES], ["build.yml"])

    def test_the_code_of_a_stranger_never_starts_it(self):
        self.assertEqual(sorted(blocks(TOP["on"], 2)), ["push", "schedule", "workflow_dispatch"])

    def test_the_jobs_are_the_ones_we_know(self):
        self.assertEqual(sorted(JOBS), ["build", "publish", "sign", "watch"])

    def test_every_job_has_the_rights_it_needs_and_no_more(self):
        self.assertIn("permissions: {}", TOP["permissions"])
        self.assertEqual({name: rights(job, 4) for name, job in JOBS.items()}, {
            "build": {"contents": "read"}, "sign": {"contents": "read"}, "publish": {"contents": "write"},
            "watch": {"contents": "read", "issues": "write"}})

    def test_only_main_signs_publishes_and_reports(self):
        for name in ("sign", "publish", "watch"):
            self.assertRegex(JOBS[name], r"(?m)^    if: [^\n]*(\n      [^\n]*)*github\.ref == 'refs/heads/main'", name)

    def test_the_key_is_in_one_step_and_the_step_runs_no_code_of_the_repository(self):
        self.assertEqual(re.findall(r"secrets\.\w+", CODE), ["secrets.LISTS_SIGNING_KEY"])
        steps = [s for s in re.split(r"(?m)^      - ", JOBS["sign"]) if "secrets." in s]
        self.assertEqual(len(steps), 1)
        self.assertTrue(steps[0].startswith("name: Sign the manifest"))
        self.assertNotIn("python", steps[0])
        self.assertNotIn("uses:", steps[0])
        self.assertNotIn("LISTS_SIGNING_KEY", CODE.replace(steps[0], ""))
        self.assertNotIn("generator/", JOBS["sign"])

    def test_every_action_is_pinned_to_a_commit(self):
        used = re.findall(r"uses: (\S+)(.*)", CODE)
        self.assertGreaterEqual(len(used), 8)
        for action, rest in used:
            self.assertRegex(action, r"\Aactions/[a-z-]+@[0-9a-f]{40}\Z")
            self.assertRegex(rest, r"\A # v\d+\.\d+\.\d+\Z")

    def test_the_checkout_leaves_no_key_behind(self):
        self.assertEqual(CODE.count("actions/checkout@"), CODE.count("persist-credentials: false"))

    def test_what_a_person_types_is_never_a_part_of_a_command(self):
        for name, job in JOBS.items():
            for step in re.split(r"(?m)^      - ", job):
                if "run:" in step:
                    self.assertNotIn("${{", step.split("run:", 1)[1].split("\n        env:")[0], name)

    def test_nothing_is_published_without_the_checks(self):
        build, publish = JOBS["build"], JOBS["publish"]
        self.assertLess(build.index("unittest"), build.index("build_lists.py --annotations"))
        self.assertLess(build.index("build_lists.py --annotations"), build.index("scan_publish.py"))
        self.assertLess(build.index("scan_publish.py"), build.index("upload-artifact"))
        self.assertLess(publish.index("check_signature.py"), publish.index("git push"))
        self.assertLess(publish.index("git push"), publish.index("publish_release.py"))


if __name__ == "__main__":
    unittest.main()
