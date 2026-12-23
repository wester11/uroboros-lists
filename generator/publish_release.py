#!/usr/bin/env python3
"""The third place the routers download from: one release that always holds the files of ``lists/``. Python 3 standard library only.

A router asks ``/releases/latest/download/<file>``, so there is one release (tag ``lists``), and it is the «latest» one: its files are replaced,
a new release is never made. Every run compares the release with ``lists/`` by sha256 and changes only what differs, so a release that was
broken by a failed run or by hand is right again after the next one, and a run that finds nothing to do makes three requests.

The order keeps a router that comes in the middle safe: everything is uploaded under temporary names first, then the lists change their names,
then the signature and the manifest. A router checks the sha256 of every list and the signature, so a mix of two builds is refused, not used.

    GITHUB_REPOSITORY=owner/name GITHUB_TOKEN=... python3 generator/publish_release.py [--lists lists]

Nothing is published without a right signature (``check_signature.py``). Exit codes: 0 the release holds ``lists/``, 1 it does not.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))        # «python -I» leaves the folder of the script out
import check_signature
import github_api

ROOT = Path(__file__).resolve().parents[1]
TAG = "lists"
NEW = ".new"                                       # the end of a temporary name
LAST = ("manifest.json.sig", "manifest.json")      # change their names after all the others
ABOUT = """Списки сервисов для роутеров UROBOROS: то же самое, что в папке `lists/`, с той же подписью.
Выпуск один и всегда последний: его файлы обновляет сборка. Роутер берёт их отсюда, когда другие адреса не отвечают.

The service lists for UROBOROS routers: the same signed files as in `lists/`. There is one release, the workflow replaces its files.

## Лицензии / Licences

Списки собраны из открытых источников, условия каждого записаны в [SOURCES.md](https://github.com/wester11/uroboros-lists/blob/main/SOURCES.md).
The lists are made from public sources; the terms of each are in [SOURCES.md](https://github.com/wester11/uroboros-lists/blob/main/SOURCES.md).
"""


def about(root=ROOT):
    """The text of the release: what it is, and the licence of every source that asks for its notice to go along with the data (``licenses/``)."""
    text = ABOUT
    for source in json.loads((root / "data" / "sources.json").read_text(encoding="utf-8"))["fetched"]:
        named = re.search(r"licenses/[a-z0-9.-]+\.txt", source["license"])
        if named:
            text += f"\n### [{source['title']}]({source['homepage']})\n\n```\n{(root / named.group(0)).read_text(encoding='utf-8').strip()}\n```\n"
    return text


def wanted(folder):
    """{name: bytes} of what the release must hold: the files the manifest names, the manifest and its signature."""
    manifest = (folder / "manifest.json").read_bytes()
    files = {}
    for name, info in json.loads(manifest)["files"].items():
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise ValueError(f"{name} is not the file of the manifest")
        files[name] = data
    files["manifest.json"], files["manifest.json.sig"] = manifest, (folder / "manifest.json.sig").read_bytes()
    return files


def is_same(asset, data):
    return asset.get("state") == "uploaded" and asset.get("digest") == "sha256:" + hashlib.sha256(data).hexdigest()


def arrived(asset, data):
    """The answer to an upload. GitHub may still be counting the digest then: the size has to do, the next run looks at the digest."""
    return is_same(asset, data) or (asset.get("state") == "uploaded" and asset.get("digest") is None and asset.get("size") == len(data))


def find(gh):
    """The release of the lists, also a draft that a failed run left; of several the published one."""
    found = [r for r in gh.pages("/releases") if r["tag_name"] == TAG]
    return min(found, key=lambda r: (bool(r["draft"]), r["id"])) if found else None


def publish(gh, files, log=print):
    release, text = find(gh), about()
    if release is None:
        release = gh.call("POST", "/releases", {"tag_name": TAG, "target_commitish": "main", "name": "Lists", "body": text, "draft": True,
                                                "prerelease": False})
        log("the release is made")
    if release.get("immutable"):
        raise ValueError("the release is immutable: its files cannot be replaced (Settings, «immutable releases» must be off)")
    base, assets = f"/releases/{release['id']}", {}
    if (release.get("body") or "").replace("\r\n", "\n").strip() != text.strip():
        gh.call("PATCH", base, {"body": text})
        log("the text of the release is renewed")
    for a in gh.pages(f"/releases/{release['id']}/assets"):
        assets[a["name"]] = a
    remove = lambda a: gh.call("DELETE", f"/releases/assets/{a['id']}", ok=(404,))
    upload = lambda name, data: gh.call("POST", base + "/assets", params={"name": name}, host=github_api.UPLOADS, raw=data)
    order = sorted(set(files) - set(LAST)) + list(LAST)
    change = [n for n in order if n not in assets or not is_same(assets[n], files[n])]
    for name in sorted(n for n in assets if n not in files):                # temporary names of a failed run, lists that are no more
        if not name.endswith(NEW):
            continue
        remove(assets.pop(name))
    ready = {}
    for name in change:
        ready[name] = upload(name + NEW if name in assets else name, files[name])
        if not arrived(ready[name], files[name]):
            raise ValueError(f"{name} came to the release with another content")
    for name in change:
        if name in assets:
            remove(assets[name])
            gh.call("PATCH", f"/releases/assets/{ready[name]['id']}", {"name": name})
    for name in sorted(n for n in assets if n not in files):
        remove(assets[name])
    latest = None if release["draft"] else gh.call("GET", "/releases/latest", ok=(404,))
    if release["draft"] or release["prerelease"] or (latest or {}).get("id") != release["id"]:
        gh.call("PATCH", base, {"draft": False, "prerelease": False, "make_latest": "true"})
        log("the release is published as the latest one")
    log(f"release {TAG}: {len(files)} files, {len(change)} replaced")
    return change


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lists", default=str(ROOT / "lists"))
    ap.add_argument("--key", default=str(ROOT / "keys" / "lists.pub"))
    args = ap.parse_args(argv)
    folder = Path(args.lists)
    wrong = check_signature.problem(folder / "manifest.json", folder / "manifest.json.sig", Path(args.key))
    if wrong:
        print(f"::error title=lists::nothing goes to the release: {wrong}")
        return 1
    try:
        publish(github_api.from_environment(), wanted(folder))
    except (github_api.ApiError, OSError, ValueError, KeyError) as e:
        print(f"::error title=lists::the release is not updated: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
