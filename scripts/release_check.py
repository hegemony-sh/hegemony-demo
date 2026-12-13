#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Check that a tag may be released: `release_check.py v1.0.0+demo.2`.

A demo release is tagged after the platform release it runs: `v<platform>`,
or `v<platform>+demo.<n>` for a later demo-only fix. The pin in platform.env
must name that platform release (not the placeholder).

`release_check.py latest <tag>`, with the published release tags on stdin
(one a line), prints `true` when the tag is the highest stable release and
`false` otherwise, so a demo for a maintenance patch of an older platform line
does not take GitHub's "Latest" mark, which the installer URL follows.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r"^v(?P<platform>\d+\.\d+\.\d+(?:-rc\.\d+)?)(?:\+demo\.(?P<n>[1-9]\d*))?$")


def pinned_version() -> str:
    for line in (ROOT / "platform.env").read_text().splitlines():
        if line.startswith("HEGEMONY_PLATFORM_VERSION="):
            return line.split("=", 1)[1].strip('"')
    return ""


def problems(tag: str) -> list[str]:
    found: list[str] = []
    match = TAG.match(tag)
    if not match:
        return [f"{tag!r} is not v<platform> or v<platform>+demo.<n>"]
    version = pinned_version()
    if version.startswith("placeholder-"):
        found.append(f"platform.env still holds the placeholder {version!r}")
    elif version != match.group("platform"):
        found.append(
            f"the tag names platform {match.group('platform')}, platform.env pins {version}"
        )
    return found


def stable_key(tag: str) -> tuple[int, int, int, int] | None:
    """Version order of a stable demo tag; None for a candidate or another tag."""
    match = TAG.match(tag)
    if not match or "-rc." in match.group("platform"):
        return None
    major, minor, patch = (int(part) for part in match.group("platform").split("."))
    return (major, minor, patch, int(match.group("n") or 0))


def is_latest(tag: str, published: list[str]) -> bool:
    """Whether tag is the highest stable release among itself and the published tags."""
    key = stable_key(tag)
    if key is None:
        return False
    others = [k for k in map(stable_key, published) if k is not None]
    return all(key >= other for other in others)


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "latest":
        tags = [line.strip() for line in sys.stdin if line.strip()]
        print("true" if is_latest(argv[2], tags) else "false")
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(argv[1])
    for problem in found:
        print(f"release_check: {problem}", file=sys.stderr)
    if not found:
        print(f"release_check: {argv[1]} may be released")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
