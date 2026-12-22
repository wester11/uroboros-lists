"""The few calls of the GitHub API that the workflow needs. Python 3 standard library only.

The token comes from the environment (``GITHUB_TOKEN``, the short-lived one of the job) and is never printed or put on a command line.
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"
TRIES = 4
MAX_WAIT = 90                    # seconds: a limit of GitHub that lasts longer is left to the next run


class ApiError(Exception):
    def __init__(self, status, text):
        super().__init__(f"GitHub API: {status} {text}")
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token goes to the two hosts above and nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send(method, url, headers, body):
    """One request -> (status, headers, bytes). The tests put their own function here."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=60) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


class GitHub:
    def __init__(self, repository, token, transport=send, sleep=time.sleep):
        if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository or ""):
            raise ValueError("a repository is named owner/name")
        if not token:
            raise ValueError("GITHUB_TOKEN is empty")
        self.base, self.token, self.transport, self.sleep = f"/repos/{repository}", token, transport, sleep

    def call(self, method, path, body=None, params=None, host=API, raw=None, ok=()):
        """-> the decoded answer (None for an empty one). A status outside 2xx and ``ok`` is an ``ApiError``.

        A limit of requests is waited out when it is short; a broken connection is tried again only for requests that change nothing twice."""
        url = host + self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {self.token}", "User-Agent": "list-fetch/1.0",
                   "X-GitHub-Api-Version": "2022-11-28"}
        data = raw
        if raw is not None:
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode("utf-8"), "application/json"
        for left in reversed(range(TRIES)):
            try:
                status, answer, text = self.transport(method, url, headers, data)
            except OSError as e:
                if not left or method == "POST":
                    raise ApiError(0, type(e).__name__)
                self.sleep(3)
                continue
            low = {k.lower(): v for k, v in answer.items()}
            limited = status == 429 or (status == 403 and ("retry-after" in low or low.get("x-ratelimit-remaining") == "0" or b"rate limit" in text))
            if left and (limited or (status >= 500 and method != "POST")):
                wait = int(low["retry-after"]) if str(low.get("retry-after", "")).isdigit() else 60 if limited else 3
                if wait <= MAX_WAIT:
                    self.sleep(wait)
                    continue
            break
        try:
            decoded = json.loads(text) if text else None
        except ValueError:
            decoded = None
        if not 200 <= status < 300 and status not in ok:
            raise ApiError(status, str(decoded.get("message", "")) if isinstance(decoded, dict) else "")
        return decoded if 200 <= status < 300 else None

    def pages(self, path, **params):
        """Every item of a list that comes in pages."""
        out = []
        for page in range(1, 51):
            part = self.call("GET", path, params={**params, "per_page": 100, "page": page}) or []
            out += part
            if len(part) < 100:
                break
        return out


def from_environment():
    return GitHub(os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN"))
