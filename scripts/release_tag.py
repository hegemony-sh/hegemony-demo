#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Choose the tag of a demo release: `release_tag.py [TAG]`.

With no TAG: v<platform> for the platform release platform.env pins, or, once
that is taken, the next v<platform>+demo.<n>. With TAG: that tag, once
release_check.py accepts it, it is not taken and it is not below a taken
demo number (such a name may be locked, see below). Prints the tag.

A tag is taken when this repository has a tag or a release of that name. The
repository has immutable releases, so a published release locks its tag for
good, even after the release is deleted, and GitHub then shows neither: the
next demo number is one above the highest one seen, never a gap, and
v<platform> is taken as soon as any v<platform>+demo.<n> exists. A tag locked
that way is still refused when the release is created (HTTP 422); the release
workflow says so.

Standard library only, so a CI job can run it with the system python3. Reads
GITHUB_REPOSITORY and a token from GITHUB_TOKEN or GH_TOKEN; the token is sent
only to api.github.com and never printed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from types import ModuleType

API = "https://api.github.com"
PER_PAGE = 100


def _release_check() -> ModuleType:
    """scripts/release_check.py, the one definition of the accepted tags."""
    path = Path(__file__).resolve().with_name("release_check.py")
    spec = importlib.util.spec_from_file_location("release_check", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release_check = _release_check()


def demo_number(tag: str, platform: str) -> int | None:
    """n for v<platform>+demo.<n>, 0 for v<platform>, None for any other tag."""
    match = release_check.TAG.match(tag)
    if not match or match.group("platform") != platform:
        return None
    return int(match.group("n") or 0)


def choose(platform: str, taken: set[str]) -> str:
    """The tag of the next release of platform, given the tags already taken."""
    numbers = [n for n in (demo_number(tag, platform) for tag in taken) if n is not None]
    if not numbers:
        return f"v{platform}"
    return f"v{platform}+demo.{max(numbers) + 1}"


def taken_names(refs: list[dict], releases: list[dict]) -> set[str]:
    """Tag names used by git refs (refs/tags/<name>) and by releases (drafts included)."""
    names = {
        ref["ref"].removeprefix("refs/tags/")
        for ref in refs
        if ref.get("ref", "").startswith("refs/tags/")
    }
    names.update(release["tag_name"] for release in releases if release.get("tag_name"))
    return names


def _get(path: str) -> list[dict]:
    request = urllib.request.Request(  # noqa: S310 - fixed https host
        f"{API}{path}", headers={"Accept": "application/vnd.github+json"}
    )
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https host
        return json.loads(response.read())


def fetch_taken(repo: str, platform: str) -> set[str]:
    """The tag names of repo's tags starting with v<platform> and of all its releases."""
    prefix = urllib.parse.quote(f"v{platform}", safe="")
    refs = _get(f"/repos/{repo}/git/matching-refs/tags/{prefix}")
    releases: list[dict] = []
    page = 1
    while True:
        batch = _get(f"/repos/{repo}/releases?per_page={PER_PAGE}&page={page}")
        releases.extend(batch)
        if len(batch) < PER_PAGE:
            break
        page += 1
    return taken_names(refs, releases)


def resolve(wanted: str, platform: str, taken: set[str]) -> tuple[str, list[str]]:
    """(tag, problems): the tag to release, and why it may not be released."""
    if not wanted:
        tag = choose(platform, taken)
        return tag, release_check.problems(tag)
    found = release_check.problems(wanted)
    next_tag = choose(platform, taken)
    hint = f"leave the tag empty to release as {next_tag}"
    if wanted in taken:
        found.append(f"{wanted} is taken: a tag or release of that name exists; {hint}")
    elif not found and wanted != next_tag:
        # Below the highest number seen, a free-looking name may still be
        # locked by a deleted immutable release: the same rule as choose().
        number = demo_number(wanted, platform)
        highest = demo_number(next_tag, platform)
        if number is not None and highest is not None and number < highest:
            found.append(f"{wanted} is at or below a demo release that exists; {hint}")
    return wanted, found


def main(argv: list[str]) -> int:
    if len(argv) > 2 or (len(argv) == 2 and argv[1].startswith("-")):
        print(__doc__, file=sys.stderr)
        return 2
    wanted = argv[1] if len(argv) == 2 else ""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("release_tag: set GITHUB_REPOSITORY (owner/name)", file=sys.stderr)
        return 2
    platform = release_check.pinned_version()
    tag, found = resolve(wanted, platform, fetch_taken(repo, platform))
    for problem in found:
        print(f"release_tag: {problem}", file=sys.stderr)
    if found:
        return 1
    print(tag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
