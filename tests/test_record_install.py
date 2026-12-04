# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""scripts/record_install.sh records an installer run and keeps its status.

A stand-in installer, served from a file:// URL, takes the place of the real
one: nothing here starts Docker or uses the network. asciinema comes from the
dev dependencies.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "record_install.sh"
ANSWER = ROOT / "scripts" / "answer_installer.py"

pytestmark = pytest.mark.skipif(shutil.which("asciinema") is None, reason="asciinema is missing")


ASKING_INSTALLER = """\
printf '\\nWhere should the demo go?\\n   Enter installs into ./hegemony-demo: '
read -r dir </dev/tty
printf '\\nGo ahead? [Y/n] '
read -r ok </dev/tty
echo "dir=[$dir] ok=[$ok]"
"""


def record(
    tmp_path: Path, installer: str | None, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Record a stand-in installer; None serves nothing at its URL."""
    fake = tmp_path / "install.sh"
    if installer is not None:
        fake.write_text(installer)
    out = tmp_path / "install.cast"
    result = subprocess.run(
        [str(SCRIPT), "--url", fake.as_uri(), *args, str(out)],
        cwd=tmp_path,
        env={**os.environ, "RECORD_TYPING_DELAY": "0", "RECORD_PAUSE": "0", **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result, out


def recorded_text(cast: Path) -> tuple[dict[str, object], str]:
    header, *events = cast.read_text().splitlines()
    output = "".join(event[2] for event in map(json.loads, events) if event[1] == "o")
    return json.loads(header), output


def test_the_recording_shows_the_command_and_the_questions_a_person_answers(
    tmp_path: Path,
) -> None:
    result, cast = record(tmp_path, ASKING_INSTALLER)
    assert result.returncode == 0, result.stderr
    header, output = recorded_text(cast)
    assert header["version"] == 2
    assert (header["width"], header["height"]) == (110, 32)
    assert f"curl -fsSL {(tmp_path / 'install.sh').as_uri()} | sh\r\n" in output
    assert "-y" not in output
    assert "Where should the demo go?" in output
    assert "Go ahead? [Y/n] y" in output  # the terminal echoes the answer
    # Enter keeps the default folder; y goes ahead.
    assert "dir=[] ok=[y]" in output


def test_a_failed_install_fails_the_recording(tmp_path: Path) -> None:
    result, cast = record(tmp_path, ASKING_INSTALLER + 'echo "lab did not start"\nexit 3\n')
    assert result.returncode == 3
    assert "the install failed (exit 3)" in result.stderr
    assert "lab did not start" in recorded_text(cast)[1]


def test_an_installer_that_cannot_be_downloaded_fails_the_recording(tmp_path: Path) -> None:
    result, _ = record(tmp_path, None, RECORD_ASK_TIMEOUT="5")
    assert result.returncode != 0


def test_a_question_that_never_comes_fails_instead_of_hanging(tmp_path: Path) -> None:
    reworded = "printf 'Proceed? ' && read -r ok </dev/tty\n"
    result, cast = record(tmp_path, reworded, RECORD_ASK_TIMEOUT="2")
    assert result.returncode != 0
    assert "did not ask 'Where should the demo go?'" in recorded_text(cast)[1]


def test_the_answered_questions_are_the_ones_install_sh_asks() -> None:
    spec = importlib.util.spec_from_file_location("answer_installer", ANSWER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    installer = (ROOT / "install.sh").read_text()
    for question, _ in module.QUESTIONS:
        assert question in installer, question


def test_plain_output_settings_do_not_reach_the_installer(tmp_path: Path) -> None:
    """NO_COLOR or HEGEMONY_PLAIN would make install.sh ask "Install into ...".

    The recording shows the default look, so they are dropped and the
    questions keep the wording the recorder waits for.
    """
    plain_aware = (
        'if [ -n "${NO_COLOR:-}${HEGEMONY_PLAIN:-}" ]; then\n'
        "  printf 'Install into ./hegemony-demo: ' && read -r dir </dev/tty\n"
        "  exit 4\n"
        "fi\n" + ASKING_INSTALLER
    )
    result, cast = record(
        tmp_path, plain_aware, NO_COLOR="1", HEGEMONY_PLAIN="1", RECORD_ASK_TIMEOUT="5"
    )
    assert result.returncode == 0, recorded_text(cast)[1]
    assert "dir=[] ok=[y]" in recorded_text(cast)[1]


def test_an_installer_that_never_asks_fails_the_recording(tmp_path: Path) -> None:
    result, cast = record(tmp_path, 'echo "nothing asked"\n')
    assert result.returncode == 1
    assert "finished without asking 'Where should the demo go?'" in recorded_text(cast)[1]


def test_the_typed_command_can_show_the_address_a_person_types(tmp_path: Path) -> None:
    """The release check fetches the release's file but shows hegemony.sh."""
    result, cast = record(
        tmp_path, ASKING_INSTALLER, "--show-url", "https://hegemony.sh/install.sh"
    )
    assert result.returncode == 0, result.stderr
    output = recorded_text(cast)[1]
    assert "curl -fsSL https://hegemony.sh/install.sh | sh\r\n" in output
    assert (tmp_path / "install.sh").as_uri() not in output
    assert "dir=[] ok=[y]" in output  # the fetched installer ran
