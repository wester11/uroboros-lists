"""A small GitHub in the memory: releases with their files, issues, limits. No network."""

import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import helper  # noqa: F401  (puts generator/ on the path)
import github_api

REPOSITORY, WORD = "owner/lists", "made-up"


class FakeGitHub:
    def __init__(self):
        self.releases, self.issues, self.labels, self.next_id = [], [], set(), 100
        self.calls, self.refuse, self.slept = [], [], []

    def client(self):
        return github_api.GitHub(REPOSITORY, WORD, transport=self.transport, sleep=self.slept.append)

    def new_id(self):
        self.next_id += 1
        return self.next_id

    def files(self):
        """What a router gets from the release: {name: bytes}."""
        return {a["name"]: a["data"] for a in self.releases[0]["assets"]}

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def transport(self, method, url, headers, body):
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}" in (github_api.API, github_api.UPLOADS), url
        assert headers["Authorization"] == f"Bearer {WORD}" and WORD not in url
        path = parts.path.removeprefix(f"/repos/{REPOSITORY}")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((method, path, query, body))
        if self.refuse:
            answer = self.refuse.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if answer is not None:
                return answer
        status, out = self.answer(method, path, query, body)
        if isinstance(out, list):
            size = int(query.get("per_page", 30))
            out = out[(int(query.get("page", 1)) - 1) * size:][:size]
        return status, {}, b"" if out is None else json.dumps(out, default=lambda b: None).encode()

    def answer(self, method, path, query, body):
        words = path.strip("/").split("/")
        if words[0] == "releases":
            return self.about_releases(method, words[1:], query, body)
        if words == ["labels"] and method == "POST":
            name = json.loads(body)["name"]
            if name in self.labels:
                return 422, {"message": "Validation Failed"}
            self.labels.add(name)
            return 201, {"name": name}
        if words[0] == "issues":
            return self.about_issues(method, words[1:], query, body)
        return 404, {"message": "Not Found"}

    def about_releases(self, method, words, query, body):
        if not words:
            if method == "GET":
                return 200, self.releases
            self.releases.append({"id": self.new_id(), "assets": [], **json.loads(body)})
            return 201, self.releases[-1]
        if words == ["latest"]:
            found = [r for r in self.releases if not r["draft"] and not r["prerelease"]]
            return (200, next((r for r in found if r.get("make_latest") == "true"), found[-1])) if found else (404, {"message": "Not Found"})
        if words[0] == "assets":
            for r in self.releases:
                for a in r["assets"]:
                    if a["id"] == int(words[1]):
                        if method == "DELETE":
                            r["assets"].remove(a)
                            return 204, None
                        wanted = json.loads(body)["name"]
                        if wanted in (x["name"] for x in r["assets"]):
                            return 422, {"message": "already_exists"}
                        a["name"] = wanted
                        return 200, a
            return 404, {"message": "Not Found"}
        release = next(r for r in self.releases if r["id"] == int(words[0]))
        if words[1:] == ["assets"]:
            if method == "GET":
                return 200, release["assets"]
            if query["name"] in (a["name"] for a in release["assets"]):
                return 422, {"message": "already_exists"}
            release["assets"].append({"id": self.new_id(), "name": query["name"], "state": "uploaded", "size": len(body), "data": body,
                                      "digest": "sha256:" + hashlib.sha256(body).hexdigest()})
            return 201, release["assets"][-1]
        release.update(json.loads(body))
        return 200, release

    def about_issues(self, method, words, query, body):
        if not words:
            if method == "GET":
                return 200, [i for i in self.issues if i["state"] == query["state"] and query["labels"] in i["labels"]]
            self.issues.append({"number": len(self.issues) + 1, "state": "open", "user": {"login": "github-actions[bot]"}, "comments": [],
                                **json.loads(body)})
            return 201, self.issues[-1]
        issue = self.issues[int(words[0]) - 1]
        if words[1:] == ["comments"]:
            issue["comments"].append(json.loads(body)["body"])
            return 201, {}
        issue.update(json.loads(body))
        return 200, issue
