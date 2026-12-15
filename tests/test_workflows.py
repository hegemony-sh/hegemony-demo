# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Every third-party action is pinned to a full commit SHA."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)(.*)$")


def test_there_are_workflows() -> None:
    assert WORKFLOWS


def test_every_action_is_pinned_to_a_commit_sha() -> None:
    unpinned: list[str] = []
    for workflow in WORKFLOWS:
        for number, line in enumerate(workflow.read_text().splitlines(), start=1):
            match = USES.match(line)
            if not match or match.group(1).startswith("./"):
                continue
            ref = match.group(1).partition("@")[2]
            if not re.fullmatch(r"[0-9a-f]{40}", ref) or "#" not in match.group(2):
                unpinned.append(f"{workflow.name}:{number}: {line.strip()}")
    assert not unpinned, "pin actions to a SHA with a version comment:\n" + "\n".join(unpinned)


def test_workflows_default_to_read_only_permissions() -> None:
    for workflow in WORKFLOWS:
        permissions = yaml.safe_load(workflow.read_text()).get("permissions")
        assert permissions in ({}, {"contents": "read"}), workflow.name


def test_the_adopt_workflow_waits_for_the_images_before_the_checks() -> None:
    """The platform announces a release before its images are published.

    The Check and E2E runs the adopt workflow starts pull the release's
    images, so a wait for every platform image comes first, under the same
    condition as the step that starts them.
    """
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "platform-release.yml").read_text())
    steps = workflow["jobs"]["adopt"]["steps"]
    names = [step.get("name") for step in steps]
    wait = steps[names.index("Wait for the platform's images")]
    push = steps[names.index("Push the branch, open the pull request, start the checks")]
    assert names.index(wait["name"]) < names.index(push["name"])
    assert wait["if"] == push["if"]
    assert wait["env"]["IMAGES"].split() == ["api", "worker", "scheduler", "ui", "egress-nflog"]
    assert "manifests/${VERSION}" in wait["run"]


def test_the_published_installer_run_is_recorded_for_the_website() -> None:
    """hegemony.sh's deploy downloads the newest `install-cast` artifact.

    Only a passing run uploads it, after the API answered, so the home page
    never plays a failed install.
    """
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "e2e.yml").read_text())
    steps = workflow["jobs"]["public"]["steps"]
    names = [step.get("name") for step in steps]
    record = steps[names.index("curl | sh, recorded")]
    assert "scripts/record_install.sh" in record["run"]
    assert "releases/download/$TAG/install.sh" in record["run"]
    assert "--show-url https://hegemony.sh/install.sh" in record["run"]
    uploads = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    kept = next(step for step in uploads if "'install-cast'" in step["with"]["name"])
    assert "if" not in kept
    assert steps.index(kept) > names.index("The API is ready")
    # A release candidate's recording is kept under another name, so the
    # website, which asks for `install-cast` by name, never plays it.
    name = kept["with"]["name"]
    assert "contains(github.event.release.tag_name || inputs.release_tag, '-rc.')" in name
    assert "&& 'install-cast-candidate' || 'install-cast'" in name


def test_a_candidate_tag_is_checked_against_its_own_pins() -> None:
    """A demo for a platform release candidate pins that candidate, not the newest stable."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    steps = workflow["jobs"]["verify"]["steps"]
    names = [step.get("name") for step in steps]
    check = steps[names.index("The pins are the newest published releases")]
    assert check["env"]["TAG"] == "${{ needs.tag.outputs.tag }}"
    assert "*-rc.*)" in check["run"]
    assert 'latest_release.py check "${platform%%+*}"' in check["run"]
    assert "*) python3 scripts/latest_release.py check ;;" in check["run"]


def test_e2e_installs_and_checks_the_checkout_it_runs_on() -> None:
    """The install job tests the commit it checked out, on the release it chose.

    With --dir (or --ref) the installer clones the demo at its own ref instead,
    so a branch that moved the platform pin ran main's release, and the checks,
    which use this checkout's compose.sh, found no stack: without pipefail an
    empty service list passed every one of them.
    """
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "e2e.yml").read_text())
    assert workflow["defaults"]["run"]["shell"] == "bash"
    steps = workflow["jobs"]["install"]["steps"]
    names = [step.get("name") for step in steps]
    install = steps[names.index("Install the demo")]["run"]
    command = next(line for line in install.splitlines() if "install.sh" in line)
    assert "--dir" not in command and "--ref" not in command
    chosen = steps[names.index("The chosen platform release is the one installed")]
    assert names.index("The chosen platform release is the one installed") > names.index(
        "Install the demo"
    )
    assert "Using the checkout at $GITHUB_WORKSPACE" in chosen["run"]
    assert "(platform $want)" in chosen["run"]
    healthy = steps[names.index("Every service is up and healthy")]["run"]
    assert "grep -qx 'api running healthy' services.txt" in healthy
    # Docker's health probe can lag the installer's /ready check: a bounded
    # wait reads the list again before it requires a healthy api.
    assert "for attempt in $(seq 1 24)" in healthy
    assert healthy.index("sleep 5") < healthy.rindex("grep -qx 'api running healthy'")


def test_the_public_release_check_only_reads() -> None:
    """It starts nothing, so a release cannot trigger a loop through it."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "public-release.yml").read_text())
    # PyYAML reads the `on` key as True.
    assert set(workflow[True]) == {"schedule", "workflow_dispatch", "pull_request"}
    assert workflow["concurrency"]["cancel-in-progress"] is True
    job = workflow["jobs"]["verify"]
    assert "permissions" not in job
    assert job["timeout-minutes"] <= 15
    runs = "\n".join(step["run"] for step in job["steps"] if "run" in step)
    for needle in ("gh workflow run", "dispatches", "gh api"):
        assert needle not in runs
    assert runs.startswith("python3 -I scripts/verify_public_release.py")


def test_the_latest_mark_is_decided_only_from_a_complete_release_list() -> None:
    """A failed listing must stop the publish, not read as "no other releases"."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    step = next(
        s
        for s in workflow["jobs"]["publish"]["steps"]
        if "release_check.py latest" in s.get("run", "")
    )
    run = step["run"]
    assert step.get("shell") == "bash" or run.index("set -o pipefail") < run.index("latest=$(")


def test_platform_reads_fall_back_to_the_workflows_own_token() -> None:
    """Anonymous API calls share 60 an hour per runner address; a release failed on it.

    Every step that reads platform releases through scripts/latest_release.py
    passes REPOS_READ_TOKEN when it is set, else the workflow's own token.
    """
    wanted = "${{ secrets.REPOS_READ_TOKEN || github.token }}"
    steps = {
        "release.yml": ("verify", "The pins are the newest published releases"),
        "e2e.yml": ("install", "Choose the platform release"),
        "platform-release.yml": ("adopt", "Pin the newest published releases"),
    }
    for name, (job, step_name) in steps.items():
        workflow = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
        step = next(s for s in workflow["jobs"][job]["steps"] if s.get("name") == step_name)
        assert step["env"]["HEGEMONY_GITHUB_TOKEN"] == wanted, name


def test_the_draft_asset_check_waits_for_the_release_list() -> None:
    """GitHub once listed a fresh draft without its assets; the check asks again."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())
    steps = workflow["jobs"]["publish"]["steps"]
    check = next(s for s in steps if s.get("name") == "Check the draft's assets")["run"]
    assert "for attempt in 1 2 3 4 5 6; do" in check
    assert "! cmp -s expected.txt attached.txt || exit 0" in check
    assert '[ "$attempt" = 6 ] || sleep 10' in check
    assert check.rstrip().endswith("exit 1")
