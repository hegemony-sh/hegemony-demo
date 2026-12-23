#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Check, without a login, that the newest stable platform release reached its users.

    verify_public_release.py [--strict] [--site https://hegemony.sh]

A metadata check: it downloads no image layers and installs nothing. The E2E
workflow (e2e.yml) runs the real install. From the newest stable platform
release (the highest plain vX.Y.Z, no drafts, no prereleases) it checks:

- its hegemony-release.json manifest names the same version;
- each container image it names is pullable anonymously, for linux/amd64;
- each pinned plugin tag still names the pinned commit;
- each pinned package is on PyPI at its version, with the wheel the manifest
  names and the same sha256;
- a demo release runs that platform version, pins it in platform.env, and
  its demo-inventory release exists;
- the installer at <site>/install.sh is the latest demo release's, by its
  SHA256SUMS;
- the documentation and the API reference at <site> describe that version.

A broken artifact is an error. A consumer that has not caught up yet (the
demo not adopted, the site not redeployed) is pending: a warning, or an error
with --strict. Exit 1 when there is an error.

Standard library only. Reads a token from GITHUB_TOKEN when set; it is sent
only to api.github.com and never printed. Every request is retried at most
four times, on a network error, HTTP 429 or a 5xx answer, after the wait its
Retry-After asks for; one longer than two minutes fails the request at once.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import http.client
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any

OWNER = "hegemony-sh"
PLATFORM_REPO = f"{OWNER}/hegemony"
DEMO_REPO = f"{OWNER}/hegemony-demo"
INVENTORY_REPO = f"{OWNER}/hegemony-demo-inventory"
API = "https://api.github.com"
PYPI = "https://pypi.org/pypi"
GHCR = "https://ghcr.io"
MANIFEST = "hegemony-release.json"
MAX_RELEASE_PAGES = 10  # 1000 releases, far past any repo here
STABLE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
DEMO_TAG = re.compile(r"^v(\d+\.\d+\.\d+)(?:\+demo\.([1-9]\d*))?$")
IMAGE_INDEX = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
ATTEMPTS = 4
MAX_RETRY_AFTER_SECONDS = 120.0


class FetchError(RuntimeError):
    """A request that failed for good: not a 404, and not fixed by retrying."""


@dataclass
class Finding:
    level: str  # ok, pending or error
    check: str
    detail: str


def _retry_after(value: str | None) -> float:
    """Seconds a Retry-After value (seconds or an HTTP date) asks for, else 0."""
    text = (value or "").strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(text)
        except (OverflowError, TypeError, ValueError):
            return 0.0
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = when.timestamp() - time.time()
    return max(seconds, 0.0) if math.isfinite(seconds) else 0.0


Opener = Callable[[urllib.request.Request, float], Any]


def _urlopen(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - https URLs only


class Http:
    """GET with bounded retries; None for a 404."""

    def __init__(
        self,
        token: str | None = None,
        opener: Opener = _urlopen,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token = token
        self.opener = opener
        self.sleep = sleep

    def get(self, url: str, headers: dict[str, str] | None = None) -> bytes | None:
        if not url.startswith("https://"):
            raise FetchError(f"refusing a non-https URL: {url}")
        # A generic client name: the site's CDN refuses urllib's default one.
        request = urllib.request.Request(  # noqa: S310 - https only
            url, headers={"User-Agent": "hegemony-release-check", **(headers or {})}
        )
        if self.token and url.startswith(f"{API}/"):
            request.add_header("Authorization", f"Bearer {self.token}")
        last = ""
        asked = 0.0
        for attempt in range(ATTEMPTS):
            if attempt:
                self.sleep(max(2**attempt, asked))
            asked = 0.0
            try:
                with self.opener(request, 30) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return None
                if error.code != 429 and error.code < 500:
                    raise FetchError(f"GET {url}: HTTP {error.code}") from error
                last = f"HTTP {error.code}"
                asked = _retry_after(error.headers.get("Retry-After"))
                if asked > MAX_RETRY_AFTER_SECONDS:
                    raise FetchError(f"GET {url}: {last}, asking to wait {asked:.0f} s") from error
            except (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                http.client.IncompleteRead,
            ) as error:
                last = str(getattr(error, "reason", error))
        raise FetchError(f"GET {url}: {last} after {ATTEMPTS} attempts")

    def json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        body = self.get(url, headers)
        return None if body is None else json.loads(body)


def stable_version(tag: str) -> tuple[int, ...] | None:
    match = STABLE.match(tag)
    return tuple(int(part) for part in match.groups()) if match else None


def newest_stable(releases: list[dict]) -> str | None:
    """The tag of the highest plain vX.Y.Z release that is neither draft nor prerelease."""
    stable = [
        release["tag_name"]
        for release in releases
        if not release.get("draft")
        and not release.get("prerelease")
        and stable_version(release.get("tag_name", ""))
    ]
    return max(stable, key=lambda tag: stable_version(tag) or ()) if stable else None


def demo_for(releases: list[dict], version: str) -> str | None:
    """The newest published, non-prerelease demo tag that runs this platform version."""
    found = []
    for release in releases:
        match = DEMO_TAG.match(release.get("tag_name", ""))
        if release.get("draft") or release.get("prerelease") or not match:
            continue
        if match.group(1) == version:
            found.append((int(match.group(2) or 0), release["tag_name"]))
    return max(found)[1] if found else None


def env_value(text: str, key: str) -> str | None:
    for line in text.splitlines():
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip().strip('"')
    return None


def sums(text: str) -> dict[str, str]:
    """name -> sha256 from a SHA256SUMS file."""
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            found[parts[1].lstrip("*")] = parts[0]
    return found


class Verifier:
    def __init__(self, http: Http, site: str) -> None:
        self.http = http
        self.site = site.rstrip("/")
        self.findings: list[Finding] = []

    def add(self, level: str, check: str, detail: str) -> None:
        self.findings.append(Finding(level, check, detail))

    def releases(self, repo: str) -> list[dict]:
        """Every release of a repo, newest first, reading all its pages."""
        listed: list[dict] = []
        for page in range(1, MAX_RELEASE_PAGES + 1):
            batch = self.http.json(f"{API}/repos/{repo}/releases?per_page=100&page={page}") or []
            listed.extend(batch)
            if len(batch) < 100:
                break
        else:
            # Every page was full: the answer below may miss older releases.
            self.add(
                "error",
                "release list",
                f"{repo} has more than {MAX_RELEASE_PAGES * 100} releases; the list was cut off",
            )
        return listed

    def run(self) -> list[Finding]:
        releases = self.releases(PLATFORM_REPO)
        tag = newest_stable(releases)
        if tag is None:
            self.add("error", "platform release", f"{PLATFORM_REPO} has no stable release")
            return self.findings
        version = tag.removeprefix("v")
        self.add("ok", "platform release", f"newest stable release {tag}")
        manifest = self.http.json(
            f"https://github.com/{PLATFORM_REPO}/releases/download/{tag}/{MANIFEST}"
        )
        if not isinstance(manifest, dict) or manifest.get("platform", {}).get("version") != version:
            self.add("error", "manifest", f"{tag} has no {MANIFEST} for version {version}")
        elif (
            manifest.get("schema_version") != 1
            or not manifest["platform"].get("images")
            or not manifest.get("plugins")
        ):
            # Without images or plugins every check below would pass on nothing.
            self.add(
                "error", "manifest", f"{MANIFEST}: not schema 1, or it lists no images or plugins"
            )
        else:
            self.add("ok", "manifest", f"{MANIFEST} names {version}")
            self.images(manifest)
            self.plugins(manifest)
        self.demo(version)
        self.installer(version)
        self.site_pages(version)
        return self.findings

    def images(self, manifest: dict) -> None:
        for ref in manifest["platform"].get("images", {}).values():
            match = re.fullmatch(r"ghcr\.io/([a-z0-9._/-]+):([\w.-]+)", ref)
            if not match:
                self.add("error", "image", f"{ref}: not a ghcr.io image reference")
                continue
            path, image_tag = match.groups()
            token = (self.http.json(f"{GHCR}/token?scope=repository:{path}:pull") or {}).get(
                "token"
            )
            index = self.http.json(
                f"{GHCR}/v2/{path}/manifests/{image_tag}",
                {"Accept": IMAGE_INDEX, "Authorization": f"Bearer {token}"},
            )
            if index is None:
                self.add("error", "image", f"{ref}: not pullable without a login")
                continue
            if "manifests" in index:
                platforms = {
                    (
                        item.get("platform", {}).get("os"),
                        item.get("platform", {}).get("architecture"),
                    )
                    for item in index["manifests"]
                }
            else:
                platforms = {self.image_platform(path, index, token)}
            if ("linux", "amd64") not in platforms:
                self.add("error", "image", f"{ref}: no linux/amd64 image")
            else:
                self.add("ok", "image", f"{ref} pullable without a login")

    def image_platform(self, path: str, manifest: dict, token: str | None) -> tuple:
        """The (os, architecture) of a single-image manifest, read from its config blob."""
        digest = manifest.get("config", {}).get("digest")
        if not digest:
            return (None, None)
        config = self.http.json(
            f"{GHCR}/v2/{path}/blobs/{digest}", {"Authorization": f"Bearer {token}"}
        )
        return ((config or {}).get("os"), (config or {}).get("architecture"))

    def plugins(self, manifest: dict) -> None:
        for plugin in manifest.get("plugins", []):
            repo, tag = f"{OWNER}/{plugin['repo']}", plugin["tag"]
            ref = self.http.json(f"{API}/repos/{repo}/git/ref/tags/{tag}")
            commit = (ref or {}).get("object", {})
            if commit.get("type") == "tag":
                commit = (self.http.json(commit["url"]) or {}).get("object", {})
            if commit.get("sha") != plugin["commit"]:
                found = commit.get("sha") or "nothing"
                self.add(
                    "error", "plugin tag", f"{repo}@{tag} names {found}, pinned {plugin['commit']}"
                )
            else:
                self.add("ok", "plugin tag", f"{repo}@{tag} names the pinned commit")
            for package in plugin.get("packages", []):
                self.package(package)

    def package(self, package: dict) -> None:
        name, version = package["name"], package["version"]
        release = self.http.json(f"{PYPI}/{name}/{version}/json")
        if release is None:
            self.add("error", "PyPI", f"{name} {version} is not on PyPI")
            return
        wheel = package.get("wheel", "").rsplit("/", 1)[-1]
        files = {item.get("filename"): item for item in release.get("urls", [])}
        if wheel not in files:
            self.add("error", "PyPI", f"{name} {version}: PyPI has no {wheel}")
        elif files[wheel].get("digests", {}).get("sha256") != package.get("sha256"):
            self.add("error", "PyPI", f"{wheel}: PyPI's sha256 differs from the manifest's")
        else:
            self.add("ok", "PyPI", f"{wheel} matches the manifest")

    def demo(self, version: str) -> None:
        releases = self.releases(DEMO_REPO)
        tag = demo_for(releases, version)
        if tag is None:
            self.add("pending", "demo", f"no demo release runs platform {version} yet")
            return
        env = (
            self.http.get(f"https://raw.githubusercontent.com/{DEMO_REPO}/{tag}/platform.env")
            or b""
        ).decode()
        pinned = env_value(env, "HEGEMONY_PLATFORM_VERSION")
        if pinned != version:
            self.add("error", "demo", f"{DEMO_REPO}@{tag} pins platform {pinned}, not {version}")
            return
        self.add("ok", "demo", f"{DEMO_REPO}@{tag} runs platform {version}")
        inventory = env_value(env, "HEGEMONY_INVENTORY_REF")
        if not inventory:
            self.add("error", "demo inventory", f"{DEMO_REPO}@{tag} pins no inventory release")
        elif self.http.json(f"{API}/repos/{INVENTORY_REPO}/git/ref/tags/{inventory}") is None:
            self.add("error", "demo inventory", f"{INVENTORY_REPO} has no tag {inventory}")
        else:
            self.add("ok", "demo inventory", f"{INVENTORY_REPO}@{inventory} exists")

    def installer(self, version: str) -> None:
        latest = self.http.json(f"{API}/repos/{DEMO_REPO}/releases/latest") or {}
        tag = latest.get("tag_name")
        if not tag:
            self.add("error", "installer", f"{DEMO_REPO} has no latest release")
            return
        match = DEMO_TAG.match(tag)
        if not match or match.group(1) != version:
            self.add("pending", "installer", f"the latest demo release {tag} is not for {version}")
        download = f"https://github.com/{DEMO_REPO}/releases/download"
        expected = sums((self.http.get(f"{download}/{tag}/SHA256SUMS") or b"").decode())
        if "install.sh" not in expected:
            # A broken release, whatever the site serves: an older installer
            # there must not turn this into "pending".
            self.add("error", "installer", f"{DEMO_REPO}@{tag}: no install.sh in SHA256SUMS")
            return
        served = self.http.get(f"{self.site}/install.sh")
        if served is None:
            self.add("error", "installer", f"{self.site}/install.sh is not served")
            return
        digest = hashlib.sha256(served).hexdigest()
        if expected.get("install.sh") == digest:
            self.add("ok", "installer", f"{self.site}/install.sh is the {tag} installer")
        elif self.older_installer(digest, tag):
            self.add("pending", "installer", f"{self.site}/install.sh is an older demo release's")
        else:
            self.add("error", "installer", f"{self.site}/install.sh matches no demo release")

    def older_installer(self, digest: str, latest: str) -> bool:
        download = f"https://github.com/{DEMO_REPO}/releases/download"
        # Stable demo releases only: the site must never serve a prerelease's.
        # Newest first, and any() stops at the first match, so a site one
        # release behind costs one download however many releases there are.
        tags = (
            r["tag_name"]
            for r in self.releases(DEMO_REPO)
            if not r.get("draft")
            and not r.get("prerelease")
            and DEMO_TAG.match(r.get("tag_name", ""))
            and r["tag_name"] != latest
        )
        return any(
            sums((self.http.get(f"{download}/{tag}/SHA256SUMS") or b"").decode()).get("install.sh")
            == digest
            for tag in tags
        )

    def site_pages(self, version: str) -> None:
        # A page that is gone is broken, not behind: only a page that names
        # an older version is pending.
        docs_page = self.http.get(f"{self.site}/docs/")
        docs = (docs_page or b"").decode(errors="replace")
        if docs_page is None:
            self.add("error", "docs", f"{self.site}/docs/ is not served")
        elif f"<strong>Hegemony {version}</strong>" in docs:
            self.add("ok", "docs", f"{self.site}/docs/ documents {version}")
        else:
            self.add("pending", "docs", f"{self.site}/docs/ does not name {version} yet")
        spec = self.http.json(f"{self.site}/api/openapi.json")
        api_version = spec.get("info", {}).get("version") if isinstance(spec, dict) else None
        if not api_version:
            self.add("error", "API reference", f"{self.site}/api/openapi.json names no API version")
        elif api_version == version:
            self.add("ok", "API reference", f"{self.site}/api/ is {version}")
        else:
            self.add(
                "pending", "API reference", f"{self.site}/api/ is {api_version}, not {version}"
            )


def report(findings: list[Finding], strict: bool) -> int:
    failing = {"error", "pending"} if strict else {"error"}
    for finding in findings:
        if finding.level == "error":
            print(f"::error title={finding.check}::{finding.detail}")
        elif finding.level == "pending":
            print(f"::warning title={finding.check}::{finding.detail}")
        else:
            print(f"ok: {finding.check}: {finding.detail}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        icon = {"ok": "✅", "pending": "⏳", "error": "❌"}
        rows = [f"| {icon[f.level]} {f.level} | {f.check} | {f.detail} |" for f in findings]
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write("### Public release\n\n| Result | Check | Detail |\n| --- | --- | --- |\n")
            out.write("\n".join(rows) + "\n")
    return 1 if any(f.level in failing for f in findings) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check, without a login, that the newest stable platform release "
        "reached its users."
    )
    parser.add_argument("--site", default="https://hegemony.sh")
    parser.add_argument("--strict", action="store_true", help="a pending consumer fails too")
    args = parser.parse_args(argv)
    http = Http(token=os.environ.get("GITHUB_TOKEN") or None)
    try:
        findings = Verifier(http, args.site).run()
    except FetchError as error:
        print(f"::error title=fetch::{error}")
        return 1
    return report(findings, args.strict)


if __name__ == "__main__":
    sys.exit(main())
