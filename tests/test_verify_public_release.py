# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""scripts/verify_public_release.py, against canned answers: no network."""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import sys
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "verify_public_release", ROOT / "scripts" / "verify_public_release.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_public_release"] = module
    spec.loader.exec_module(module)
    return module


vpr = _load()

API = "https://api.github.com/repos/hegemony-sh"
DOWNLOAD = "https://github.com/hegemony-sh"
INSTALLER = b"#!/bin/sh\necho demo 1.0.3\n"
OLD_INSTALLER = b"#!/bin/sh\necho demo 1.0.2\n"
WHEEL = "hegemony_inventory_git-0.6.3-py3-none-any.whl"
WHEEL_SHA = "b" * 64
COMMIT = "c" * 40
IMAGE = "https://ghcr.io/v2/hegemony-sh/hegemony/api/manifests/1.0.3"
PYPI_JSON = "https://pypi.org/pypi/hegemony-inventory-git/0.6.3/json"
PLUGIN_REF = f"{API}/hegemony-inventory-plugins/git/ref/tags/v0.6.3"
DEMO_ENV = "https://raw.githubusercontent.com/hegemony-sh/hegemony-demo/v1.0.3/platform.env"
MANIFEST = f"{DOWNLOAD}/hegemony/releases/download/v1.0.3/hegemony-release.json"
INVENTORY_REF = f"{API}/hegemony-demo-inventory/git/ref/tags/v2026.11.09"
SITE_INSTALLER = "https://hegemony.sh/install.sh"


def _sums(body: bytes) -> bytes:
    return f"{hashlib.sha256(body).hexdigest()}  install.sh\n".encode()


def _release(tag: str, **extra: Any) -> dict:
    return {"tag_name": tag, "draft": False, "prerelease": False, **extra}


def _world() -> dict[str, Any]:
    """URL -> answer for a release that reached every consumer."""
    package = {
        "name": "hegemony-inventory-git",
        "version": "0.6.3",
        "wheel": f"{DOWNLOAD}/hegemony-inventory-plugins/releases/download/v0.6.3/{WHEEL}",
        "sha256": WHEEL_SHA,
    }
    manifest = {
        "schema_version": 1,
        "platform": {
            "version": "1.0.3",
            "images": {"api": "ghcr.io/hegemony-sh/hegemony/api:1.0.3"},
        },
        "plugins": [
            {
                "repo": "hegemony-inventory-plugins",
                "tag": "v0.6.3",
                "commit": COMMIT,
                "packages": [package],
            }
        ],
    }
    return {
        f"{API}/hegemony/releases?per_page=100&page=1": [
            _release("v1.0.3"),
            _release("v1.1.0-rc.1", prerelease=True),
            _release("v1.0.4-rc.1", prerelease=True),
            _release("v1.0.2"),
            _release("v9.0.0", draft=True),
        ],
        MANIFEST: manifest,
        "https://ghcr.io/token?scope=repository:hegemony-sh/hegemony/api:pull": {"token": "t"},
        IMAGE: {
            "manifests": [
                {"platform": {"os": "linux", "architecture": "amd64"}},
                {"platform": {"os": "unknown", "architecture": "unknown"}},
            ]
        },
        PLUGIN_REF: {"object": {"type": "commit", "sha": COMMIT}},
        PYPI_JSON: {"urls": [{"filename": WHEEL, "digests": {"sha256": WHEEL_SHA}}]},
        f"{API}/hegemony-demo/releases?per_page=100&page=1": [
            _release("v1.0.3"),
            _release("v1.0.2+demo.1"),
        ],
        DEMO_ENV: b'HEGEMONY_PLATFORM_VERSION=1.0.3\nHEGEMONY_INVENTORY_REF="v2026.11.09"\n',
        INVENTORY_REF: {"object": {"sha": "d" * 40}},
        f"{API}/hegemony-demo/releases/latest": _release("v1.0.3"),
        f"{DOWNLOAD}/hegemony-demo/releases/download/v1.0.3/SHA256SUMS": _sums(INSTALLER),
        f"{DOWNLOAD}/hegemony-demo/releases/download/v1.0.2+demo.1/SHA256SUMS": _sums(
            OLD_INSTALLER
        ),
        SITE_INSTALLER: INSTALLER,
        "https://hegemony.sh/docs/": b"<span>Documentation for <strong>Hegemony 1.0.3</strong>",
        "https://hegemony.sh/api/openapi.json": {"info": {"version": "1.0.3"}},
    }


class FakeHttp(vpr.Http):
    def __init__(self, world: dict[str, Any]) -> None:
        super().__init__()
        self.world = world

    def get(self, url: str, headers: dict[str, str] | None = None) -> bytes | None:
        answer = self.world.get(url)
        if answer is None or isinstance(answer, bytes):
            return answer
        return json.dumps(answer).encode()


def _run(world: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    findings = vpr.Verifier(FakeHttp(world), "https://hegemony.sh").run()
    grouped: dict[str, list[tuple[str, str]]] = {"ok": [], "pending": [], "error": []}
    for finding in findings:
        grouped[finding.level].append((finding.check, finding.detail))
    return grouped


def test_a_release_that_reached_every_consumer_passes() -> None:
    result = _run(_world())
    assert result["error"] == [], result
    assert result["pending"] == [], result
    checks = {check for check, _ in result["ok"]}
    assert checks == {
        "platform release", "manifest", "image", "plugin tag", "PyPI", "demo",
        "demo inventory", "installer", "docs", "API reference",
    }  # fmt: skip
    assert ("platform release", "newest stable release v1.0.3") in result["ok"]


def test_the_newest_stable_release_is_the_highest_version_not_the_newest_date() -> None:
    releases = [_release("v1.1.0"), _release("v1.0.4"), _release("v1.2.0-rc.1", prerelease=True)]
    assert vpr.newest_stable(releases) == "v1.1.0"
    # Older first, and 10 sorts before 9 as text: only numeric order picks v1.0.10.
    assert vpr.newest_stable([_release("v1.0.9"), _release("v1.0.10")]) == "v1.0.10"
    assert vpr.newest_stable([_release("v1.0.0-rc.1", prerelease=True)]) is None


def test_no_stable_release_is_an_error() -> None:
    world = _world()
    world[f"{API}/hegemony/releases?per_page=100&page=1"] = [
        _release("v1.0.0-rc.1", prerelease=True)
    ]
    result = _run(world)
    assert result["error"] == [("platform release", "hegemony-sh/hegemony has no stable release")]


BROKEN = {
    "no manifest": ("manifest", MANIFEST, None),
    "manifest lists nothing": (
        "manifest",
        MANIFEST,
        {"schema_version": 1, "platform": {"version": "1.0.3"}, "plugins": []},
    ),
    "manifest of another schema": (
        "manifest",
        MANIFEST,
        {"schema_version": 2, "platform": {"version": "1.0.3", "images": {"api": "x"}}},
    ),
    "image not public": ("image", IMAGE, None),
    "no amd64 image": (
        "image",
        IMAGE,
        {"manifests": [{"platform": {"os": "linux", "architecture": "arm64"}}]},
    ),
    "plugin tag moved": ("plugin tag", PLUGIN_REF, {"object": {"type": "commit", "sha": "e" * 40}}),
    "not on PyPI": ("PyPI", PYPI_JSON, None),
    "PyPI digest differs": (
        "PyPI",
        PYPI_JSON,
        {"urls": [{"filename": WHEEL, "digests": {"sha256": "f" * 64}}]},
    ),
    "demo pins another platform": ("demo", DEMO_ENV, b"HEGEMONY_PLATFORM_VERSION=1.0.2\n"),
    "no inventory tag": ("demo inventory", INVENTORY_REF, None),
    "installer tampered": ("installer", SITE_INSTALLER, b"tampered"),
    "installer missing": ("installer", SITE_INSTALLER, None),
}


@pytest.mark.parametrize("case", BROKEN)
def test_a_broken_artifact_is_an_error(case: str) -> None:
    check, url, answer = BROKEN[case]
    world = _world()
    world[url] = answer
    result = _run(world)
    assert [c for c, _ in result["error"]] == [check], result


def test_an_annotated_plugin_tag_is_followed_to_its_commit() -> None:
    world = _world()
    world[PLUGIN_REF] = {
        "object": {"type": "tag", "url": f"{API}/hegemony-inventory-plugins/git/tags/1234"}
    }
    world[f"{API}/hegemony-inventory-plugins/git/tags/1234"] = {"object": {"sha": COMMIT}}
    assert _run(world)["error"] == []


def test_consumers_that_have_not_caught_up_are_pending() -> None:
    world = _world()
    world[f"{API}/hegemony-demo/releases?per_page=100&page=1"] = [_release("v1.0.2+demo.1")]
    world[f"{API}/hegemony-demo/releases/latest"] = _release("v1.0.2+demo.1")
    world[f"{DOWNLOAD}/hegemony-demo/releases/download/v1.0.2+demo.1/SHA256SUMS"] = _sums(
        OLD_INSTALLER
    )
    world[SITE_INSTALLER] = OLD_INSTALLER
    world["https://hegemony.sh/docs/"] = b"<strong>Hegemony 1.0.2</strong>"
    world["https://hegemony.sh/api/openapi.json"] = {"info": {"version": "1.0.2"}}
    result = _run(world)
    assert result["error"] == [], result
    assert [check for check, _ in result["pending"]] == [
        "demo", "installer", "docs", "API reference",
    ]  # fmt: skip


def test_the_site_serving_the_previous_installer_is_pending() -> None:
    world = _world()
    world[SITE_INSTALLER] = OLD_INSTALLER
    result = _run(world)
    assert result["error"] == []
    assert result["pending"] == [
        ("installer", "https://hegemony.sh/install.sh is an older demo release's")
    ]


def test_the_site_serving_a_prerelease_installer_is_an_error() -> None:
    world = _world()
    rc_installer = b"#!/bin/sh\necho demo 1.1.0-rc.1\n"
    world[f"{API}/hegemony-demo/releases?per_page=100&page=1"] = [
        _release("v1.0.3"),
        _release("v1.1.0-rc.1", prerelease=True),
        _release("v1.0.2+demo.1"),
    ]
    world[f"{DOWNLOAD}/hegemony-demo/releases/download/v1.1.0-rc.1/SHA256SUMS"] = _sums(
        rc_installer
    )
    world[SITE_INSTALLER] = rc_installer
    result = _run(world)
    assert result["error"] == [
        ("installer", "https://hegemony.sh/install.sh matches no demo release")
    ]


def test_a_latest_release_without_installer_checksums_is_an_error() -> None:
    # Even while the site still serves an older installer, which alone is pending.
    world = _world()
    world[SITE_INSTALLER] = OLD_INSTALLER
    world[f"{DOWNLOAD}/hegemony-demo/releases/download/v1.0.3/SHA256SUMS"] = None
    result = _run(world)
    assert result["error"] == [
        ("installer", "hegemony-sh/hegemony-demo@v1.0.3: no install.sh in SHA256SUMS")
    ]
    assert result["pending"] == []


def test_releases_past_the_first_page_are_read() -> None:
    # A hundred newer prereleases push the stable release to page 2.
    world = _world()
    world[f"{API}/hegemony/releases?per_page=100&page=1"] = [
        _release(f"v1.1.0-rc.{n}", prerelease=True) for n in range(100, 0, -1)
    ]
    world[f"{API}/hegemony/releases?per_page=100&page=2"] = [_release("v1.0.3")]
    result = _run(world)
    assert ("platform release", "newest stable release v1.0.3") in result["ok"], result


def test_a_release_list_past_the_page_limit_is_an_error() -> None:
    world = _world()
    full = [_release(f"v1.1.0-rc.{n}", prerelease=True) for n in range(100)]
    for page in range(1, vpr.MAX_RELEASE_PAGES + 1):
        world[f"{API}/hegemony/releases?per_page=100&page={page}"] = full
    result = _run(world)
    assert (
        "release list",
        "hegemony-sh/hegemony has more than 1000 releases; the list was cut off",
    ) in result["error"], result


def test_the_site_serving_an_installer_many_releases_old_is_pending() -> None:
    world = _world()
    old = [f"v1.0.2+demo.{n}" for n in range(7, 0, -1)]
    world[f"{API}/hegemony-demo/releases?per_page=100&page=1"] = [
        _release("v1.0.3"),
        *(_release(tag) for tag in old),
    ]
    for tag in old:
        world[f"{DOWNLOAD}/hegemony-demo/releases/download/{tag}/SHA256SUMS"] = _sums(
            f"#!/bin/sh\necho demo {tag}\n".encode()
        )
    world[SITE_INSTALLER] = f"#!/bin/sh\necho demo {old[-1]}\n".encode()
    result = _run(world)
    assert result["error"] == [], result
    assert result["pending"] == [
        ("installer", "https://hegemony.sh/install.sh is an older demo release's")
    ]


@pytest.mark.parametrize(
    ("url", "answer", "finding"),
    [
        ("https://hegemony.sh/docs/", None, ("docs", "https://hegemony.sh/docs/ is not served")),
        (
            "https://hegemony.sh/api/openapi.json",
            None,
            ("API reference", "https://hegemony.sh/api/openapi.json names no API version"),
        ),
        (
            "https://hegemony.sh/api/openapi.json",
            {"info": {}},
            ("API reference", "https://hegemony.sh/api/openapi.json names no API version"),
        ),
    ],
)
def test_a_missing_site_page_is_an_error_not_pending(
    url: str, answer: Any, finding: tuple[str, str]
) -> None:
    world = _world()
    world[url] = answer
    result = _run(world)
    assert result["error"] == [finding], result
    assert result["pending"] == []


CONFIG = "https://ghcr.io/v2/hegemony-sh/hegemony/api/blobs/sha256:cfg"


@pytest.mark.parametrize(
    ("config", "level"),
    [
        ({"os": "linux", "architecture": "amd64"}, "ok"),
        ({"os": "linux", "architecture": "arm64"}, "error"),
        (None, "error"),
    ],
)
def test_a_single_image_manifest_is_checked_through_its_config(
    config: dict | None, level: str
) -> None:
    world = _world()
    world[IMAGE] = {"config": {"digest": "sha256:cfg"}}
    world[CONFIG] = config
    result = _run(world)
    assert "image" in {check for check, _ in result[level]}, result


def test_a_demo_fix_release_counts_for_its_platform_version() -> None:
    releases = [_release("v1.0.3"), _release("v1.0.3+demo.2"), _release("v1.0.3+demo.1")]
    assert vpr.demo_for(releases, "1.0.3") == "v1.0.3+demo.2"
    assert vpr.demo_for([_release("v1.0.3", prerelease=True)], "1.0.3") is None


def test_report_fails_on_errors_and_with_strict_on_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    pending = [vpr.Finding("ok", "docs", "fine"), vpr.Finding("pending", "demo", "not yet")]
    assert vpr.report(pending, strict=False) == 0
    assert vpr.report(pending, strict=True) == 1
    assert vpr.report([vpr.Finding("error", "PyPI", "gone")], strict=False) == 1
    out = capsys.readouterr().out
    assert "::warning title=demo::not yet" in out
    assert "::error title=PyPI::gone" in out
    assert "| ⏳ pending | demo | not yet |" in summary.read_text()


# ------------------------------------------------------------------ requests


class _Response:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def _error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://x", code, "boom", headers, None)


def _opener(answers: list[Any]) -> tuple[Any, list[Any]]:
    seen: list[Any] = []

    def opener(request: Any, timeout: float) -> _Response:
        seen.append(request)
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return _Response(answer)

    return opener, seen


def test_requests_retry_a_bounded_number_of_times() -> None:
    sleeps: list[float] = []
    opener, seen = _opener([_error(503), urllib.error.URLError("reset"), b"ok"])
    http = vpr.Http(opener=opener, sleep=sleeps.append)
    assert http.get("https://pypi.org/x") == b"ok"
    assert len(seen) == 3
    assert sleeps == [2, 4]

    opener, seen = _opener([_error(429)] * 4)
    with pytest.raises(vpr.FetchError, match="after 4 attempts"):
        vpr.Http(opener=opener, sleep=lambda _: None).get("https://pypi.org/x")
    assert len(seen) == 4


def test_a_retry_waits_as_retry_after_asks() -> None:
    sleeps: list[float] = []
    # The wait belongs to its own answer: the 503 after it is back to the backoff.
    opener, _ = _opener([_error(429, "60"), _error(503), _error(429, "soon"), b"ok"])
    assert vpr.Http(opener=opener, sleep=sleeps.append).get("https://pypi.org/x") == b"ok"
    assert sleeps == [60, 4, 8]

    when = format_datetime(datetime.now(UTC) + timedelta(seconds=60), usegmt=True)
    opener, _ = _opener([_error(429, when), b"ok"])
    sleeps.clear()
    assert vpr.Http(opener=opener, sleep=sleeps.append).get("https://pypi.org/x") == b"ok"
    assert len(sleeps) == 1 and 50 < sleeps[0] <= 60

    opener, _ = _opener([_error(429, "Wed, 21 Oct 9999999999 07:28:00 GMT"), b"ok"])
    sleeps.clear()
    assert vpr.Http(opener=opener, sleep=sleeps.append).get("https://pypi.org/x") == b"ok"
    assert sleeps == [2]


def test_too_long_a_retry_after_fails_at_once() -> None:
    sleeps: list[float] = []
    opener, seen = _opener([_error(429, "3600")])
    with pytest.raises(vpr.FetchError, match="asking to wait 3600 s"):
        vpr.Http(opener=opener, sleep=sleeps.append).get("https://pypi.org/x")
    assert len(seen) == 1 and sleeps == []

    # A number too long for a float is a long wait too, not an unreadable value.
    opener, seen = _opener([_error(429, "9" * 400)])
    with pytest.raises(vpr.FetchError, match="asking to wait"):
        vpr.Http(opener=opener, sleep=sleeps.append).get("https://pypi.org/x")
    assert len(seen) == 1 and sleeps == []


def test_a_connection_dropped_while_reading_is_retried() -> None:
    opener, seen = _opener(
        [ConnectionResetError("reset"), http.client.IncompleteRead(b"par"), b"ok"]
    )
    assert vpr.Http(opener=opener, sleep=lambda _: None).get("https://pypi.org/x") == b"ok"
    assert len(seen) == 3


def test_a_404_is_none_and_other_client_errors_fail_at_once() -> None:
    opener, seen = _opener([_error(404)])
    assert vpr.Http(opener=opener, sleep=lambda _: None).get("https://pypi.org/x") is None
    opener, seen = _opener([_error(403)])
    with pytest.raises(vpr.FetchError, match="HTTP 403"):
        vpr.Http(opener=opener, sleep=lambda _: None).get("https://pypi.org/x")
    assert len(seen) == 1
    with pytest.raises(vpr.FetchError, match="non-https"):
        vpr.Http().get("http://example.com")


def test_the_token_goes_to_the_github_api_only() -> None:
    opener, seen = _opener([b"{}", b"{}"])
    http = vpr.Http(token="secret", opener=opener, sleep=lambda _: None)
    http.get("https://api.github.com/repos/x")
    http.get("https://pypi.org/pypi/x/json")
    assert seen[0].get_header("Authorization") == "Bearer secret"
    assert seen[1].get_header("Authorization") is None
    # The site's CDN refuses urllib's default client name.
    assert "Python-urllib" not in str(seen[1].header_items())
