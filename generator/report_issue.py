#!/usr/bin/env python3
"""One issue in the repository while something has been broken for more than two days. Python 3 standard library only.

It reads ``status/last_check.json``: what is broken and since when. A trouble younger than two days is a warning of the run and nothing more
(a site is down for a night quite often). An older one opens one issue; the issue follows the state (the text is replaced, nobody is notified
again) and is closed with a comment when nothing old is left. The check itself is watched too: no successful one for two days is a trouble.

    GITHUB_REPOSITORY=owner/name GITHUB_TOKEN=... python3 generator/report_issue.py [--status status]

Exit codes: 0 the issue says what is so, 1 GitHub did not take it.
"""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))        # «python -I» leaves the folder of the script out
import github_api
import state

ROOT = Path(__file__).resolve().parents[1]
LABEL = "source-broken"
AUTHOR = "github-actions[bot]"
PATIENCE = timedelta(days=2)
TITLE = "Источник списков не работает больше двух дней / A source of the lists has been broken for two days"
CHECKS = "checks"                   # the name of the trouble «the check itself does not run»


def old_problems(check, now):
    """-> [(source, since, [what])] of what has been broken for longer than ``PATIENCE``."""
    if check is None:
        return []                    # nothing has been checked yet
    rows = [(p["source"], p["since"], p["what"]) for p in check["problems"]]
    if check.get("checked_at"):
        rows.append((CHECKS, check["checked_at"], ["ни одной удачной проверки / no successful check"]))
    out = []
    for source, since, what in rows:
        began = state.parse_stamp(since)
        if began is not None and now - began > PATIENCE:
            out.append((source, since, what))
    return sorted(out)


def text_of(rows):
    lines = ["Роутеры ничего не теряют: вместо сломанного источника берётся его последняя хорошая копия, списки остаются рабочими.",
             "Но свежее из него не приходит. Посмотрите, жив ли адрес из `data/sources.json`.", "",
             "The routers lose nothing: the last good copy is used instead of a broken source. Nothing fresh comes from it, though.", "",
             "| Что / what | С какого времени / since | Почему / why |", "|---|---|---|"]
    for source, since, what in rows:
        lines.append(f"| `{source}` | {since} | {'<br>'.join(w.replace('|', '/') for w in what)} |")
    lines += ["", "`shrunk`, `grown`: источник резко стал меньше или больше. Если так и должно быть, запустите сборку вручную "
              "(Actions, `build-lists`, Run workflow) и впишите его имя в поле `accept`.",
              "`license-changed`: у источника сменился текст лицензии, её нужно прочитать.",
              "`lists`: список стоит на месте по нашей причине (например, пропал обязательный адрес) или в нём слишком много имён: "
              "роутер проверяет не больше 64 имён одного сервиса, лишние ждут снаружи. Уберите ненужные через `skip` в `data/lists.json`.",
              "`mirror:…`: один из адресов, откуда скачивают роутеры, отдаёт не то.", "",
              "Закроется само, когда всё заработает. / Closes itself when everything is well again."]
    return "\n".join(lines) + "\n"


def report(gh, rows, log=print):
    found = [i for i in gh.pages("/issues", state="open", labels=LABEL) if "pull_request" not in i and i["user"]["login"] == AUTHOR]
    issue = min(found, key=lambda i: i["number"]) if found else None
    if rows and issue is None:
        gh.call("POST", "/labels", {"name": LABEL, "color": "d73a4a", "description": "opened and closed by the workflow"}, ok=(422,))
        issue = gh.call("POST", "/issues", {"title": TITLE, "body": text_of(rows), "labels": [LABEL]})
        log(f"issue #{issue['number']} is opened")
    elif rows:
        if (issue.get("body") or "").replace("\r\n", "\n").strip() != text_of(rows).strip():
            gh.call("PATCH", f"/issues/{issue['number']}", {"body": text_of(rows)})
        log(f"issue #{issue['number']} stays open")
    elif issue is not None:
        gh.call("POST", f"/issues/{issue['number']}/comments", {"body": "Всё снова работает. / Everything is well again."})
        gh.call("PATCH", f"/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        log(f"issue #{issue['number']} is closed")
    else:
        log("nothing has been broken for two days: no issue")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--status", default=str(ROOT / "status"))
    args = ap.parse_args(argv)
    rows = old_problems(state.read_check(Path(args.status) / "last_check.json"), datetime.now(timezone.utc))
    try:
        report(github_api.from_environment(), rows)
    except (github_api.ApiError, ValueError) as e:
        print(f"::warning title=lists::the issue is not written: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
