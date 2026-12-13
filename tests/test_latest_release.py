# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""scripts/latest_release.py: the newest platform release and the wheels it was built with."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 64
WHEEL_URL = "https://files.pythonhosted.org/packages/ad/f1/0123abcd/hegemony_inventory_git-0.6.0-py3-none-any.whl"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "latest_release", ROOT / "scripts" / "latest_release.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["latest_release"] = module
    spec.loader.exec_module(module)
    return module


lr = _load()


def _release(tag: str, at: str = "2026-01-01T00:00:00Z", *, draft: bool = False) -> dict:
    return {"tag_name": tag, "published_at": at, "draft": draft}


def _file(name: str, url: str | None = None, sha: str = SHA, kind: str = "bdist_wheel") -> dict:
    """One file of a PyPI release, as pypi.org/pypi/<name>/<version>/json lists it."""
    return {
        "filename": name,
        "packagetype": kind,
        "url": url or f"https://files.pythonhosted.org/packages/ad/f1/0123abcd/{name}",
        "digests": {"sha256": sha},
    }


def _pypi_release(version: str, files: list[dict]) -> dict:
    return {"info": {"version": version}, "urls": files}


def test_the_newest_stable_release_wins_over_later_candidates() -> None:
    releases = [
        _release("v1.0.0", "2026-12-01T10:00:00Z"),
        _release("v1.1.0-rc.1", "2026-12-10T10:00:00Z"),
        _release("v0.9.0", "2026-11-01T10:00:00Z"),
    ]
    assert lr.pick_latest(releases) == "1.0.0"
    assert lr.pick_latest([*releases, _release("v1.0.1", "2026-12-12T10:00:00Z")]) == "1.0.1"
    # Version order, not publication time, picks among stable releases: a
    # maintenance release of an older line does not replace the newest line.
    newer_line = [*releases, _release("v1.1.0", "2026-12-20T10:00:00Z")]
    assert lr.pick_latest([*newer_line, _release("v1.0.4", "2026-12-21T10:00:00Z")]) == "1.1.0"


def test_a_candidate_counts_while_there_is_no_stable_release() -> None:
    releases = [
        _release("v1.0.0-rc.1", "2026-11-01T10:00:00Z"),
        _release("v1.0.0-rc.2", "2026-11-02T10:00:00Z"),
    ]
    assert lr.pick_latest(releases) == "1.0.0-rc.2"
    assert lr.pick_latest([*releases, _release("v1.0.0", "2026-11-03T10:00:00Z")]) == "1.0.0"


def test_drafts_and_other_tags_are_not_published_releases() -> None:
    releases = [
        _release("v9.9.0-rc.2", "2026-11-01T10:00:00Z"),
        _release("v9.9.0-rc.3", "2026-11-02T10:00:00Z", draft=True),
        _release("v9.9.0", "2026-11-02T11:00:00Z", draft=True),
        _release("nightly", "2026-11-03T10:00:00Z"),
        {"tag_name": "v9.9.0-rc.4", "published_at": None, "draft": False},
    ]
    assert lr.pick_latest(releases) == "9.9.0-rc.2"
    with pytest.raises(LookupError):
        lr.pick_latest([_release("v9.9.0", draft=True)])


def test_the_distribution_name_of_a_wheel_prefix() -> None:
    assert lr.distribution("hegemony_inventory_git-") == "hegemony-inventory-git"
    assert lr.distribution("hegemony_secret_1password-") == "hegemony-secret-1password"


def test_the_wheel_comes_with_its_published_digest() -> None:
    release = _pypi_release(
        "0.6.0",
        [
            _file("hegemony_inventory_git-0.6.0-py3-none-any.whl", url=WHEEL_URL),
            _file("hegemony_inventory_git-0.6.0.tar.gz", kind="sdist"),
        ],
    )
    assert lr.wheel_pair(release, "hegemony_inventory_git-") == f"{SHA}@{WHEEL_URL}"


@pytest.mark.parametrize(
    "files",
    [
        [],
        [_file("hegemony_inventory_git-0.6.0.tar.gz", kind="sdist")],
        [_file("hegemony_inventory_git-0.6.0-py3-none-any.whl", sha="")],
        [
            _file("hegemony_inventory_git-0.6.0-py3-none-any.whl"),
            _file("hegemony_inventory_git-0.6.0-py3-none-any.whl"),
        ],
        # Only PyPI's own file host, and the URL must end in the file it names.
        [
            _file(
                "hegemony_inventory_git-0.6.0-py3-none-any.whl",
                url="https://example.invalid/hegemony_inventory_git-0.6.0-py3-none-any.whl",
            )
        ],
        [
            _file(
                "hegemony_inventory_git-0.6.0-py3-none-any.whl",
                url="https://files.pythonhosted.org/packages/ad/other-0.6.0-py3-none-any.whl",
            )
        ],
    ],
)
def test_a_missing_ambiguous_unhashed_or_foreign_wheel_is_refused(files: list[dict]) -> None:
    with pytest.raises(LookupError):
        lr.wheel_pair(_pypi_release("0.6.0", files), "hegemony_inventory_git-")


def test_render_replaces_only_the_two_pins() -> None:
    text = (
        "# a comment that mentions HEGEMONY_PLATFORM_VERSION\n"
        "HEGEMONY_PLATFORM_VERSION=9.9.0-rc.1\n"
        "HEGEMONY_PLATFORM_REPO=https://github.com/hegemony-sh/hegemony.git\n"
        'HEGEMONY_PLUGIN_WHEELS="old@https://example.invalid/x.whl"\n'
    )
    out = lr.render(text, "9.9.0-rc.3", f"{SHA}@{WHEEL_URL}")
    assert lr.pinned(out) == ("9.9.0-rc.3", f"{SHA}@{WHEEL_URL}")
    assert out.splitlines()[0] == "# a comment that mentions HEGEMONY_PLATFORM_VERSION"
    assert "HEGEMONY_PLATFORM_REPO=https://github.com/hegemony-sh/hegemony.git" in out


def test_resolve_takes_the_wheels_from_pypi_at_the_versions_the_platform_pins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = {repo.split("/", 1)[1]: f"v0.{i}.0" for i, (repo, _) in enumerate(lr.WHEELS)}
    pins = {name: {"ref": ref, "commit": "0" * 40} for name, ref in refs.items()}
    pypi: dict[tuple[str, str], dict] = {}
    expected = []
    for repo, prefix in lr.WHEELS:
        version = refs[repo.split("/", 1)[1]][1:]
        name = f"{prefix}{version}-py3-none-any.whl"
        pypi[(lr.distribution(prefix), version)] = _pypi_release(version, [_file(name)])
        expected.append(f"{SHA}@https://files.pythonhosted.org/packages/ad/f1/0123abcd/{name}")
    answers = {
        "/repos/hegemony-sh/hegemony/releases?per_page=100": [
            _release("v9.9.0", "2026-11-02T10:00:00Z"),
            _release("v9.9.1-rc.1", "2026-11-03T10:00:00Z"),
        ],
        "/repos/hegemony-sh/hegemony/contents/.github/plugin-pins.json?ref=v9.9.0": pins,
    }
    calls: list[str] = []

    def get(path: str, accept: str = "") -> bytes:
        calls.append(path)
        return json.dumps(answers[path]).encode()

    monkeypatch.setattr(lr, "_get", get)
    monkeypatch.setattr(lr, "_pypi", lambda name, version: pypi[(name, version)])
    assert lr.resolve() == ("9.9.0", " ".join(expected))
    # GitHub is asked only about the platform; the wheels come from PyPI.
    assert calls == list(answers)


def test_the_demo_adds_a_plugin_from_each_plugin_repository() -> None:
    assert {repo for repo, _ in lr.WHEELS} == {
        "hegemony-sh/hegemony-inventory-plugins",
        "hegemony-sh/hegemony-notification-plugins",
        "hegemony-sh/hegemony-secret-plugins",
        "hegemony-sh/hegemony-step-plugins",
    }


def test_check_fails_when_the_pin_is_older(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "platform.env").write_text(
        f'HEGEMONY_PLATFORM_VERSION=9.9.0-rc.2\nHEGEMONY_PLUGIN_WHEELS="{SHA}@{WHEEL_URL}"\n'
    )
    monkeypatch.setattr(lr, "ROOT", tmp_path)
    monkeypatch.setattr(lr, "resolve", lambda: ("9.9.0-rc.3", f"{SHA}@{WHEEL_URL}"))
    assert lr.main(["latest_release.py", "check"]) == 1
    assert "the newest release is 9.9.0-rc.3" in capsys.readouterr().err

    assert lr.main(["latest_release.py", "write"]) == 0
    assert lr.main(["latest_release.py", "check"]) == 0


def test_platform_env_pins_one_wheel_per_listed_plugin() -> None:
    _, wheels = lr.pinned((ROOT / "platform.env").read_text())
    names = [pair.rsplit("/", 1)[1] for pair in wheels.split()]
    assert len(names) == len(lr.WHEELS)
    for _repo, prefix in lr.WHEELS:
        matching = [pair for pair in wheels.split() if pair.rsplit("/", 1)[1].startswith(prefix)]
        assert len(matching) == 1, prefix
        assert matching[0].split("@", 1)[1].startswith(lr.PYPI_FILES)
