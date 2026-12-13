#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The newest published platform release, and the plugin wheels that go with it.

    latest_release.py show    print what the newest releases are
    latest_release.py write   pin them in platform.env
    latest_release.py check   fail when platform.env pins anything older

"Newest published" is the published stable platform GitHub release with the
highest version, drafts not counted. Release candidates count only while there is no
stable release yet (before 1.0.0), so the demo can run them before launch and
afterwards stays on stable releases. The plugin wheels the demo adds (every
plugin of the four plugin repositories that the images do not already ship)
are not chosen separately: their versions come from the plugin releases that
this platform release was built with (its .github/plugin-pins.json), so the
wheel always matches the plugin SDK inside the images. The wheels themselves
and their sha256 digests come from PyPI, where the plugin repositories publish
them.

Standard library only, so a CI job can run it with the system python3. Reads
a token from HEGEMONY_GITHUB_TOKEN or GITHUB_TOKEN while the platform
repository is private; it is sent only to api.github.com and never printed.
PyPI needs no token.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLATFORM_REPO = "hegemony-sh/hegemony"
INVENTORY_REPO = "hegemony-sh/hegemony-inventory-plugins"
NOTIFICATION_REPO = "hegemony-sh/hegemony-notification-plugins"
STEP_REPO = "hegemony-sh/hegemony-step-plugins"
# The wheels the demo adds on top of the images: (plugin repository, wheel name
# prefix). The images already ship the other plugins of these four repositories,
# so with these the demo runs every plugin they publish.
WHEELS = (
    (INVENTORY_REPO, "hegemony_inventory_git-"),
    (INVENTORY_REPO, "hegemony_inventory_netbox-"),
    (NOTIFICATION_REPO, "hegemony_notification_shoutrrr_presets-"),
    (NOTIFICATION_REPO, "hegemony_notification_webhook_presets-"),
    ("hegemony-sh/hegemony-secret-plugins", "hegemony_secret_1password-"),
    (STEP_REPO, "hegemony_transport_asyncssh-"),
    (STEP_REPO, "hegemony_transport_scrapli-"),
)
API = "https://api.github.com"
PYPI = "https://pypi.org/pypi"
# Where PyPI serves its files. A wheel URL anywhere else is refused, here and
# in deploy/compose/fetch-wheels.sh.
PYPI_FILES = "https://files.pythonhosted.org/packages/"
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?$")


def pick_latest(releases: list[dict]) -> str:
    """The most recently published stable release, as X.Y.Z.

    A release candidate (X.Y.Z-rc.N) only while no stable release is published.
    """
    published = [
        r
        for r in releases
        if not r.get("draft") and r.get("published_at") and VERSION.match(r.get("tag_name", ""))
    ]
    stable = [r for r in published if "-rc." not in r["tag_name"]]
    candidates = stable or published
    if not candidates:
        raise LookupError(f"{PLATFORM_REPO} has no published release")

    # Version order, not publication time: a maintenance release of an older
    # line, published later, does not replace the newest line. A stable
    # release sorts after its candidates.
    def order(release: dict) -> tuple[int, int, int, int]:
        match = VERSION.match(release["tag_name"])
        assert match is not None  # noqa: S101 - published only holds matching tags
        major, minor, patch, rc = match.groups()
        return (int(major), int(minor), int(patch), int(rc) if rc else 1 << 30)

    return max(candidates, key=order)["tag_name"].removeprefix("v")


def distribution(prefix: str) -> str:
    """The PyPI project of a wheel prefix: hegemony_inventory_git- is hegemony-inventory-git."""
    return prefix.removesuffix("-").replace("_", "-")


def wheel_pair(release: dict, prefix: str) -> str:
    """'<sha256>@<url>' for the one wheel of a PyPI release whose name starts with prefix.

    release is PyPI's JSON for one version of a project (pypi.org/pypi/<name>/<version>/json).
    """
    files = [
        f
        for f in release.get("urls", [])
        if f.get("packagetype") == "bdist_wheel"
        and f.get("filename", "").startswith(prefix)
        and f["filename"].endswith(".whl")
    ]
    version = release.get("info", {}).get("version")
    if len(files) != 1:
        raise LookupError(f"{prefix}{version}: expected one wheel on PyPI, found {len(files)}")
    digest = files[0].get("digests", {}).get("sha256") or ""
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise LookupError(f"{files[0]['filename']}: PyPI reports no sha256 digest")
    url = files[0].get("url", "")
    if not (url.startswith(PYPI_FILES) and url.endswith("/" + files[0]["filename"])):
        raise LookupError(f"{files[0]['filename']}: unexpected download URL {url}")
    return f"{digest}@{url}"


def render(text: str, version: str, wheels: str) -> str:
    """platform.env with the version and wheel lines replaced, everything else kept."""
    out = []
    for line in text.splitlines():
        if line.startswith("HEGEMONY_PLATFORM_VERSION="):
            line = f"HEGEMONY_PLATFORM_VERSION={version}"
        elif line.startswith("HEGEMONY_PLUGIN_WHEELS="):
            line = f'HEGEMONY_PLUGIN_WHEELS="{wheels}"'
        out.append(line)
    return "\n".join(out) + "\n"


def pinned(text: str) -> tuple[str, str]:
    values = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key in ("HEGEMONY_PLATFORM_VERSION", "HEGEMONY_PLUGIN_WHEELS"):
            values[key] = value.strip('"')
    return values.get("HEGEMONY_PLATFORM_VERSION", ""), values.get("HEGEMONY_PLUGIN_WHEELS", "")


def _get(path: str, accept: str = "application/vnd.github+json") -> bytes:
    request = urllib.request.Request(f"{API}{path}", headers={"Accept": accept})  # noqa: S310
    token = os.environ.get("HEGEMONY_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https host
        return response.read()


def _pypi(name: str, version: str) -> dict:
    request = urllib.request.Request(  # noqa: S310 - fixed https host
        f"{PYPI}/{name}/{version}/json", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https host
        return json.loads(response.read())


def resolve() -> tuple[str, str]:
    """(platform version, HEGEMONY_PLUGIN_WHEELS value) for the newest platform release."""
    releases = json.loads(_get(f"/repos/{PLATFORM_REPO}/releases?per_page=100"))
    version = pick_latest(releases)
    pins = json.loads(
        _get(
            f"/repos/{PLATFORM_REPO}/contents/.github/plugin-pins.json?ref=v{version}",
            accept="application/vnd.github.raw+json",
        )
    )
    pairs = []
    for repo, prefix in WHEELS:
        plugin_version = pins[repo.split("/", 1)[1]]["ref"].removeprefix("v")
        pairs.append(wheel_pair(_pypi(distribution(prefix), plugin_version), prefix))
    return version, " ".join(pairs)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("show", "write", "check"):
        print(__doc__, file=sys.stderr)
        return 2
    env = ROOT / "platform.env"
    version, wheels = resolve()
    if argv[1] == "show":
        print(f"HEGEMONY_PLATFORM_VERSION={version}")
        print(f'HEGEMONY_PLUGIN_WHEELS="{wheels}"')
        return 0
    if argv[1] == "write":
        env.write_text(render(env.read_text(), version, wheels))
        print(f"latest_release: platform.env now pins platform {version}")
        return 0
    have_version, have_wheels = pinned(env.read_text())
    problems = []
    if have_version != version:
        problems.append(
            f"platform.env pins platform {have_version}, the newest release is {version}"
        )
    if have_wheels != wheels:
        problems.append(
            "platform.env pins other plugin wheels than that platform release was built with"
        )
    for problem in problems:
        print(f"latest_release: {problem}", file=sys.stderr)
    if problems:
        print("latest_release: run `python3 scripts/latest_release.py write`", file=sys.stderr)
        return 1
    print(f"latest_release: platform.env pins the newest releases (platform {version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
