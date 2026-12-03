# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""scripts/release_tag.py: the tag a "Run workflow" release gets."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("release_tag", ROOT / "scripts/release_tag.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_tag"] = module
    spec.loader.exec_module(module)
    return module


release_tag = _load()


@pytest.fixture
def pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """platform.env in a temporary tree pinning platform 1.0.1."""
    (tmp_path / "platform.env").write_text("HEGEMONY_PLATFORM_VERSION=1.0.1\n")
    monkeypatch.setattr(release_tag.release_check, "ROOT", tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/demo")
    return tmp_path


def _serve(monkeypatch: pytest.MonkeyPatch, tags: list[str], releases: list[str]) -> list[str]:
    """Answer the GitHub API calls from these tags and releases; return the paths asked."""
    asked: list[str] = []

    def get(path: str) -> list[dict]:
        asked.append(path)
        if "/git/matching-refs/tags/" in path:
            prefix = path.rsplit("/", 1)[1]
            return [{"ref": f"refs/tags/{t}"} for t in tags if t.startswith(prefix)]
        page = int(path.rsplit("page=", 1)[1])
        rows = [{"tag_name": r} for r in releases]
        size = release_tag.PER_PAGE
        return rows[(page - 1) * size : page * size]

    monkeypatch.setattr(release_tag, "_get", get)
    return asked


def test_the_first_release_of_a_platform_is_named_after_it() -> None:
    assert release_tag.choose("1.0.1", {"v1.0.0", "v1.0.0+demo.3", "v1.0.10"}) == "v1.0.1"


def test_a_taken_platform_tag_gets_the_first_demo_number() -> None:
    assert release_tag.choose("1.0.1", {"v1.0.1"}) == "v1.0.1+demo.1"


def test_the_next_demo_number_is_above_the_highest_never_a_gap() -> None:
    # demo.1 may be locked by a deleted immutable release that GitHub no longer shows.
    taken = {"v1.0.1", "v1.0.1+demo.2", "v1.0.1+demo.5", "v1.0.10+demo.9"}
    assert release_tag.choose("1.0.1", taken) == "v1.0.1+demo.6"


def test_a_demo_tag_alone_means_the_platform_tag_is_taken() -> None:
    # The 2026-12-03 case: v1.0.1 locked by a deleted release, v1.0.1+demo.1 published.
    assert release_tag.choose("1.0.1", {"v1.0.1+demo.1"}) == "v1.0.1+demo.2"


def test_release_candidates_count_on_their_own() -> None:
    taken = {"v1.0.0-rc.1", "v1.0.0-rc.2+demo.1"}
    assert release_tag.choose("1.0.0-rc.2", taken) == "v1.0.0-rc.2+demo.2"
    assert release_tag.choose("1.0.0", taken) == "v1.0.0"


def test_tags_and_releases_both_take_a_name() -> None:
    refs = [{"ref": "refs/tags/v1.0.1"}, {"ref": "refs/heads/main"}]
    releases = [{"tag_name": "v1.0.1+demo.1", "draft": True}, {"tag_name": ""}]
    assert release_tag.taken_names(refs, releases) == {"v1.0.1", "v1.0.1+demo.1"}


def test_main_prints_the_next_free_tag(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = _serve(monkeypatch, tags=["v1.0.1", "v1.0.10"], releases=["v1.0.1+demo.1"])
    assert release_tag.main(["release_tag.py"]) == 0
    assert capsys.readouterr().out == "v1.0.1+demo.2\n"
    assert asked[0] == "/repos/example/demo/git/matching-refs/tags/v1.0.1"


def test_main_reads_every_page_of_releases(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    releases = [f"v0.{i}.0" for i in range(release_tag.PER_PAGE)] + ["v1.0.1"]
    asked = _serve(monkeypatch, tags=[], releases=releases)
    assert release_tag.main(["release_tag.py"]) == 0
    assert capsys.readouterr().out == "v1.0.1+demo.1\n"
    assert sum("/releases?" in path for path in asked) == 2


def test_main_takes_a_free_tag_that_release_check_accepts(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, tags=["v1.0.1"], releases=[])
    assert release_tag.main(["release_tag.py", "v1.0.1+demo.7"]) == 0
    assert capsys.readouterr().out == "v1.0.1+demo.7\n"


@pytest.mark.parametrize(
    ("tag", "reason"),
    [
        ("v1.0.0", "platform.env pins 1.0.1"),
        ("v1.0.1+demo.0", "is not v<platform>"),
        ("1.0.1", "is not v<platform>"),
        ("v1.0.1", "v1.0.1 is taken"),
        ("v1.0.1+demo.1", "release as v1.0.1+demo.2"),
    ],
)
def test_main_refuses_a_tag_that_may_not_be_released(
    pin: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tag: str,
    reason: str,
) -> None:
    _serve(monkeypatch, tags=["v1.0.1"], releases=["v1.0.1+demo.1"])
    assert release_tag.main(["release_tag.py", tag]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert reason in captured.err


@pytest.mark.parametrize("tag", ["v1.0.1", "v1.0.1+demo.1", "v1.0.1+demo.2"])
def test_main_refuses_a_free_name_below_a_taken_demo_number(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tag: str
) -> None:
    # v1.0.1 and demo.1 may be locked by deleted immutable releases GitHub no longer shows.
    _serve(monkeypatch, tags=["v1.0.1+demo.3"], releases=[])
    assert release_tag.main(["release_tag.py", tag]) == 1
    assert "release as v1.0.1+demo.4" in capsys.readouterr().err


def test_main_takes_the_next_number_or_above(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, tags=["v1.0.1+demo.3"], releases=[])
    assert release_tag.main(["release_tag.py", "v1.0.1+demo.4"]) == 0
    assert release_tag.main(["release_tag.py", "v1.0.1+demo.9"]) == 0
    assert capsys.readouterr().out == "v1.0.1+demo.4\nv1.0.1+demo.9\n"


def test_main_refuses_while_the_pin_is_a_placeholder(
    pin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (pin / "platform.env").write_text("HEGEMONY_PLATFORM_VERSION=placeholder-9.9.9-rc\n")
    _serve(monkeypatch, tags=[], releases=[])
    assert release_tag.main(["release_tag.py"]) == 1
    assert "placeholder" in capsys.readouterr().err


def test_main_needs_the_repository(pin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY")
    assert release_tag.main(["release_tag.py"]) == 2
    assert release_tag.main(["release_tag.py", "a", "b"]) == 2


def _release_workflow() -> dict:
    import yaml

    return yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())


def test_the_release_workflow_runs_on_a_tag_and_on_run_workflow() -> None:
    workflow = _release_workflow()
    on = workflow[True]  # PyYAML reads the key `on` as True.
    assert on["push"] == {"tags": ["v*"]}
    assert on["workflow_dispatch"]["inputs"]["tag"]["required"] is False


def test_only_the_publish_job_may_write() -> None:
    jobs = _release_workflow()["jobs"]
    assert jobs["publish"]["permissions"] == {"contents": "write", "actions": "write"}
    for name, job in jobs.items():
        if name != "publish":
            assert "permissions" not in job or job["permissions"] in ({}, {"contents": "read"})


def test_the_verify_job_checks_the_chosen_tag_and_commit() -> None:
    steps = _release_workflow()["jobs"]["verify"]["steps"]
    assert steps[0]["with"] == {
        "ref": "${{ needs.tag.outputs.sha }}",
        "persist-credentials": False,
    }
    check = next(step for step in steps if "release_check.py" in step.get("run", ""))
    assert check["env"]["TAG"] == "${{ needs.tag.outputs.tag }}"


def test_the_release_is_published_only_after_its_assets_are_checked() -> None:
    steps = _release_workflow()["jobs"]["publish"]["steps"]
    runs = [step.get("run", "") for step in steps]
    create = next(i for i, run in enumerate(runs) if "gh release create" in run)
    check = next(i for i, run in enumerate(runs) if "SHA256SUMS" in run and "assets" in run)
    publish = next(i for i, run in enumerate(runs) if "--draft=false" in run)
    e2e = next(i for i, run in enumerate(runs) if "gh workflow run e2e.yml" in run)
    reserve = next(i for i, run in enumerate(runs) if "git/refs" in run)
    assert steps[reserve]["if"] == "github.event_name == 'workflow_dispatch'"
    assert "--draft" in runs[create] and "--verify-tag" in runs[create]
    assert "--target" not in runs[create]
    assert '"$object" != "$SHA"' in runs[publish]
    assert reserve < create < check < publish < e2e
