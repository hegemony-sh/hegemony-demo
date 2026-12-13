# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""install.sh and compose.sh, driven as subprocesses against a fake `docker`.

Nothing here talks to a Docker daemon, pulls an image or uses the network:
the fake answers the few questions the preflight asks, and the clone tests
clone local repositories.
"""

from __future__ import annotations

import json
import os
import pty
import re
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# What the UI port binds to with a host address: compared with, never bound.
ALL_INTERFACES = "0.0.0.0"  # noqa: S104
TOOLS = [
    "awk", "base64", "basename", "bash", "cat", "chmod", "cut", "df", "dirname", "env",
    "git", "grep", "head", "id", "ls", "mkdir", "mv", "readlink", "rm", "sed", "sh", "stat",
    "tail", "touch", "tr", "uname", "curl", "mktemp", "date", "sleep", "tee", "rmdir",
]  # fmt: skip

FAKE_DOCKER = """#!/bin/sh
# Answers what install.sh asks; FAKE_* variables shape the answers.
case "$1" in
  info)
    [ "${FAKE_DOCKER_DOWN:-0}" = 1 ] && exit 1
    case "$*" in
      *MemTotal*) echo "${FAKE_MEMORY:-17179869184}" ;;
      *DockerRootDir*) echo "${FAKE_ROOT_DIR:-/}" ;;
    esac
    exit 0 ;;
  compose)
    [ "$2" = version ] && { echo "${FAKE_COMPOSE:-2.29.1}"; exit 0; }
    echo "tag=${HEGEMONY_IMAGE_TAG:-} docker $*" >> "${FAKE_LOG:-/dev/null}"
    echo "${BUILDX_BAKE_ENTITLEMENTS_FS:-unset}" > "${FAKE_BAKE_FS:-/dev/null}"
    exit 0 ;;
  ps)
    [ "${FAKE_DOCKER_DOWN:-0}" = 1 ] && exit 1
    [ -z "${FAKE_CONTAINERS:-}" ] || echo "$FAKE_CONTAINERS"; exit 0 ;;
  volume) [ -z "${FAKE_VOLUMES:-}" ] || echo "$FAKE_VOLUMES"; exit 0 ;;
  version) echo "${FAKE_CLIENT_OS:-linux}"; exit 0 ;;
esac
exit 0
"""

FAKE_DF = """#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "fake 999999999 1 ${FAKE_FREE_KIB:-104857600} 1% /"
"""


@dataclass
class Sandbox:
    root: Path
    checkout: Path
    platform: Path
    bin: Path
    env: dict[str, str] = field(default_factory=dict)

    def run(
        self, *args: str, script: str = "install.sh", **env: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(self.checkout / script), *args],
            cwd=self.root,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=60,
        )


def _copy_checkout(dest: Path) -> None:
    for rel in (
        "install.sh", "demo", "platform.env", "spec/basic.yaml", "dist/demo.env",
        "deploy/lab/lab.sh",
    ):  # fmt: skip
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest / rel)
    shutil.copytree(
        ROOT / "deploy" / "compose",
        dest / "deploy" / "compose",
        ignore=shutil.ignore_patterns(".local", "plugin-wheels"),
    )


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def sandbox(tmp_path: Path) -> Iterator[Sandbox]:
    checkout = tmp_path / "work" / "demo"
    _copy_checkout(checkout)
    platform = tmp_path / "platform"
    (platform / "deploy" / "compose").mkdir(parents=True)
    (platform / "deploy" / "compose" / "docker-compose.prod.yml").write_text("services: {}\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in TOOLS:
        found = shutil.which(tool)
        if found:
            (bin_dir / tool).symlink_to(found)
    # The host's processor must not decide the result: report x86-64, which
    # the installer supports, and pass everything else to the real uname.
    real_uname = shutil.which("uname")
    fake_uname = f'#!/bin/sh\n[ "$1" = -m ] && {{ echo x86_64; exit 0; }}\nexec {real_uname} "$@"\n'
    for name, script in (("docker", FAKE_DOCKER), ("df", FAKE_DF), ("uname", fake_uname)):
        (bin_dir / name).unlink(missing_ok=True)
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path / "home"),
        "HEGEMONY_PLATFORM_DIR": str(platform),
        "HEGEMONY_PLATFORM_VERSION": "1.0.0-rc.1",
        "FAKE_ROOT_DIR": str(tmp_path),
        "HEGEMONY_SKIP_RESOURCE_CHECKS": "0",
    }
    yield Sandbox(tmp_path, checkout, platform, bin_dir, env)


def _local_env(sandbox: Sandbox) -> dict[str, str]:
    path = sandbox.checkout / "deploy/compose/.local/demo.env"
    return dict(
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if "=" in line and line[0] != "#"
    )


# ---------------------------------------------------------------- options


def test_help_names_every_token_variable(sandbox: Sandbox) -> None:
    result = sandbox.run("--help")
    assert result.returncode == 0
    for name in ("HEGEMONY_GIT_TOKEN", "HEGEMONY_GHCR_TOKEN"):
        assert name in result.stdout


def test_help_states_the_requirements_the_checks_enforce(sandbox: Sandbox) -> None:
    result = sandbox.run("--help")
    assert result.returncode == 0
    text = " ".join(result.stdout.split())
    script = (ROOT / "install.sh").read_text()
    limits = dict(re.findall(r"^((?:MIN|WANT)_\w+_GIB)=(\d+)$", script, re.MULTILINE))
    assert f"{limits['MIN_MEMORY_GIB']} GiB for Docker at least" in text
    assert f"{limits['WANT_MEMORY_GIB']} GiB recommended" in text
    assert f"{limits['MIN_DISK_GIB']} GiB free for Docker at least" in text
    assert f"{limits['WANT_DISK_GIB']} GiB recommended" in text
    assert "Compose 2.24 or newer" in text
    assert "Docker Compose 2.24 or newer is required" in script
    for needle in ("x86-64 only", "WSL 2", "Apple Silicon", "git, curl, bash"):
        assert needle in text


def test_version_is_main_until_stamped(sandbox: Sandbox) -> None:
    assert sandbox.run("--version").stdout.strip() == "main"


def test_an_unknown_option_is_refused(sandbox: Sandbox) -> None:
    result = sandbox.run("--bogus")
    assert result.returncode == 1
    assert "unknown option" in result.stderr


# -------------------------------------------------------------- preflight


def test_preflight_passes_on_a_good_machine(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight")
    assert result.returncode == 0, result.stderr
    assert "Preflight checks passed" in result.stdout
    assert not (sandbox.root / "hegemony-demo").exists(), "preflight must not create anything"
    assert "\033[" not in result.stdout + result.stderr, "off a terminal the output is plain"
    assert "[hegemony-demo] Preflight checks passed." in result.stdout


def _run_on_terminal(
    sandbox: Sandbox, *args: str, stderr_to_terminal: bool = True, **env: str
) -> str:
    """install.sh with its output on a pseudo-terminal, as a person sees it."""
    controller, terminal = pty.openpty()
    with subprocess.Popen(
        ["sh", str(sandbox.checkout / "install.sh"), *args],
        cwd=sandbox.root,
        env={**sandbox.env, "TERM": "xterm-256color", "LANG": "C.UTF-8", **env},
        stdin=subprocess.DEVNULL,
        stdout=terminal,
        stderr=terminal if stderr_to_terminal else subprocess.DEVNULL,
    ) as process:
        os.close(terminal)
        output = b""
        while True:
            try:
                chunk = os.read(controller, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        assert process.wait(timeout=60) == 0, output
    os.close(controller)
    return output.decode()


def test_preflight_on_a_terminal_has_colours_and_emojis(sandbox: Sandbox) -> None:
    output = _run_on_terminal(sandbox, "--preflight")
    assert "\033[32m✔" in output
    assert "🔍" in output
    assert "Preflight checks passed." in output
    assert "[hegemony-demo]" not in output


def test_redirected_stderr_keeps_the_output_plain(sandbox: Sandbox) -> None:
    # `install.sh 2>errors.log` must not write colour codes into the log.
    output = _run_on_terminal(sandbox, "--preflight", stderr_to_terminal=False)
    assert "\033[" not in output
    assert "[hegemony-demo] Preflight checks passed." in output


def test_no_color_keeps_a_terminal_plain(sandbox: Sandbox) -> None:
    output = _run_on_terminal(sandbox, "--preflight", NO_COLOR="1")
    assert "\033[" not in output
    assert "[hegemony-demo] Preflight checks passed." in output


def test_preflight_needs_docker(sandbox: Sandbox) -> None:
    (sandbox.bin / "docker").unlink()
    result = sandbox.run("--preflight")
    assert result.returncode == 1
    assert "docker is required" in result.stderr


def test_preflight_needs_a_running_daemon(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", FAKE_DOCKER_DOWN="1")
    assert result.returncode == 1
    assert "cannot talk to the Docker daemon" in result.stderr


def _windows_docker(sandbox: Sandbox) -> tuple[Path, Path]:
    """Docker Desktop's Windows client, as WSL finds it without the integration.

    Returns the drive mount root and the directory of the `docker` shim.
    """
    drive = sandbox.root / "mnt"
    shim_dir = drive / "c" / "Program Files" / "Docker" / "Docker" / "resources" / "bin"
    shim_dir.mkdir(parents=True)
    (sandbox.bin / "docker").rename(shim_dir / "docker")
    return drive, shim_dir


def test_preflight_in_wsl_refuses_the_windows_docker_client(sandbox: Sandbox) -> None:
    drive, shim_dir = _windows_docker(sandbox)
    result = sandbox.run(
        "--preflight",
        PATH=f"{sandbox.bin}:{shim_dir}",
        HEGEMONY_WSL_MOUNT_ROOT=str(drive),
        WSL_DISTRO_NAME="Debian",  # the automatic detection, without HEGEMONY_WSL
    )
    assert result.returncode == 1
    assert "Docker Desktop's Windows client" in result.stderr
    assert str(shim_dir / "docker") in result.stderr
    assert "Settings > Resources > WSL integration: turn on Debian" in result.stderr
    assert "wsl --shutdown" in result.stderr
    assert "/usr/bin/docker" in result.stderr
    assert "Docker is running" not in result.stdout, "it stops before the other Docker checks"


def test_preflight_in_wsl_refuses_a_docker_that_reports_a_windows_client(
    sandbox: Sandbox,
) -> None:
    result = sandbox.run("--preflight", HEGEMONY_WSL="1", FAKE_CLIENT_OS="windows")
    assert result.returncode == 1
    assert "Docker Desktop's Windows client" in result.stderr


def test_preflight_in_wsl_accepts_a_linux_docker(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", HEGEMONY_WSL="1", WSL_DISTRO_NAME="Debian")
    assert result.returncode == 0, result.stderr
    assert "Preflight checks passed" in result.stdout


def test_preflight_outside_wsl_does_not_check_the_docker_client(sandbox: Sandbox) -> None:
    drive, shim_dir = _windows_docker(sandbox)
    result = sandbox.run(
        "--preflight",
        PATH=f"{sandbox.bin}:{shim_dir}",
        HEGEMONY_WSL="0",
        HEGEMONY_WSL_MOUNT_ROOT=str(drive),
        FAKE_CLIENT_OS="windows",
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("version", ["1.29.2", "2.20.3", "v2.23.0"])
def test_preflight_needs_compose_2_24(sandbox: Sandbox, version: str) -> None:
    result = sandbox.run("--preflight", FAKE_COMPOSE=version)
    assert result.returncode == 1
    assert "Compose 2.24 or newer" in result.stderr


@pytest.mark.parametrize("machine", ["arm64", "aarch64"])
def test_preflight_refuses_arm(sandbox: Sandbox, machine: str) -> None:
    uname = sandbox.bin / "uname"
    uname.unlink()
    uname.write_text(f'#!/bin/sh\n[ "$1" = -m ] && echo {machine} || echo Linux\n')
    uname.chmod(0o755)
    result = sandbox.run("--preflight")
    assert result.returncode == 1
    assert "x86-64 only" in result.stderr


def test_preflight_refuses_too_little_memory(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", FAKE_MEMORY=str(4 * 2**30))
    assert result.returncode == 1
    assert "4 GiB of memory" in result.stderr


def test_preflight_warns_below_the_recommended_memory(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", FAKE_MEMORY=str(7 * 2**30))
    assert result.returncode == 0
    assert "8 GiB is recommended" in result.stderr


def test_preflight_refuses_too_little_disk(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", FAKE_FREE_KIB=str(10 * 2**20))
    assert result.returncode == 1
    assert "only 10 GiB free" in result.stderr


def test_resource_checks_can_be_skipped(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight", FAKE_MEMORY=str(2**30), HEGEMONY_SKIP_RESOURCE_CHECKS="1")
    assert result.returncode == 0
    assert "skipping the memory and disk checks" in result.stderr


# ------------------------------------------------------------ install path


def test_the_placeholder_pin_needs_a_version(sandbox: Sandbox) -> None:
    env = dict(sandbox.env)
    del env["HEGEMONY_PLATFORM_VERSION"]
    sandbox.env = env
    pin = (sandbox.checkout / "platform.env").read_text()
    if "HEGEMONY_PLATFORM_VERSION=placeholder-" not in pin:
        pytest.skip("platform.env pins a release")
    result = sandbox.run("--no-up")
    assert result.returncode == 1
    assert "pins no platform release yet" in result.stderr


def test_no_up_writes_a_private_password_and_does_not_print_it(sandbox: Sandbox) -> None:
    result = sandbox.run("--no-up")
    assert result.returncode == 0, result.stderr
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    assert stat.S_IMODE(local.stat().st_mode) == 0o600
    values = _local_env(sandbox)
    password = values["HEGEMONY_DEMO_PASSWORD"]
    assert len(password) == 24 and password.isalnum()
    assert len(values["KEYCLOAK_ADMIN_PASSWORD"]) == 24
    assert password != values["KEYCLOAK_ADMIN_PASSWORD"]
    key = values["HEGEMONY_REGISTRY_TOKEN_KEY"]
    assert len(key) == 64 and all(c in "0123456789abcdef" for c in key)
    assert key not in result.stdout + result.stderr
    assert values["HEGEMONY_PLATFORM_VERSION"] == "1.0.0-rc.1"
    assert values["HEGEMONY_PLATFORM_DIR"] == str(sandbox.platform)
    assert password not in result.stdout + result.stderr


def test_a_second_run_keeps_the_password(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    first = _local_env(sandbox)
    assert sandbox.run("--no-up").returncode == 0
    again = _local_env(sandbox)
    assert again["HEGEMONY_DEMO_PASSWORD"] == first["HEGEMONY_DEMO_PASSWORD"]
    assert again["HEGEMONY_REGISTRY_TOKEN_KEY"] == first["HEGEMONY_REGISTRY_TOKEN_KEY"]


def test_a_chosen_password_is_used(sandbox: Sandbox) -> None:
    result = sandbox.run("--no-up", HEGEMONY_DEMO_PASSWORD="correct-horse-battery")
    assert result.returncode == 0, result.stderr
    assert _local_env(sandbox)["HEGEMONY_DEMO_PASSWORD"] == "correct-horse-battery"


@pytest.mark.parametrize(
    "password", ["short", "has space in it", "quote'in-the-middle", "$dollar-sign-x"]
)
def test_a_weak_or_unsafe_password_is_refused(sandbox: Sandbox, password: str) -> None:
    result = sandbox.run("--no-up", HEGEMONY_DEMO_PASSWORD=password)
    assert result.returncode == 1
    assert "HEGEMONY_DEMO_PASSWORD must be" in result.stderr


def test_without_a_host_address_nothing_is_published_beyond_this_machine(
    sandbox: Sandbox,
) -> None:
    assert sandbox.run("--no-up").returncode == 0
    values = _local_env(sandbox)
    for name in ("HEGEMONY_DEMO_HOST_ADDRESS", "UI_BIND_ADDRESS", "HEGEMONY_API_EXTERNAL_URL"):
        assert name not in values


@pytest.mark.parametrize("how", ["option", "environment"])
def test_a_host_address_publishes_the_ui_and_points_links_at_it(sandbox: Sandbox, how: str) -> None:
    if how == "option":
        result = sandbox.run("--no-up", "--host-address", "192.168.1.50")
    else:
        result = sandbox.run("--no-up", HEGEMONY_DEMO_HOST_ADDRESS="demo.lab.example")
    assert result.returncode == 0, result.stderr
    address = "192.168.1.50" if how == "option" else "demo.lab.example"
    values = _local_env(sandbox)
    assert values["HEGEMONY_DEMO_HOST_ADDRESS"] == address
    assert values["UI_BIND_ADDRESS"] == ALL_INTERFACES
    assert values["HEGEMONY_API_EXTERNAL_URL"] == f"http://{address}:8080/api"
    assert "trusted network" in result.stderr


def test_a_host_address_is_kept_until_turned_off(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up", "--host-address", "192.168.1.50").returncode == 0
    first = _local_env(sandbox)
    assert sandbox.run("--no-up").returncode == 0
    kept = _local_env(sandbox)
    assert kept["HEGEMONY_API_EXTERNAL_URL"] == "http://192.168.1.50:8080/api"
    assert kept["HEGEMONY_DEMO_PASSWORD"] == first["HEGEMONY_DEMO_PASSWORD"]
    assert sandbox.run("--no-up", "--host-address", "off").returncode == 0
    off = _local_env(sandbox)
    assert "HEGEMONY_API_EXTERNAL_URL" not in off and "UI_BIND_ADDRESS" not in off
    assert off["HEGEMONY_DEMO_PASSWORD"] == first["HEGEMONY_DEMO_PASSWORD"]


@pytest.mark.parametrize(
    "address",
    [
        "localhost",
        "LOCALHOST",
        "box.localhost",
        "127.0.0.1",
        "127.1.2.3",
        ALL_INTERFACES,
        "999.999.999.999",
        "192.168.1",
        "192.168.1.50.7",
        "demo.-lab",
        "demo-.lab",
        "a" * 64 + ".example",
        "has space",
        "a/b",
        "x:8080",
        "-x",
        "a..b",
        "$(id)",
    ],
)
def test_a_host_address_devices_cannot_use_is_refused(sandbox: Sandbox, address: str) -> None:
    result = sandbox.run("--no-up", "--host-address", address)
    assert result.returncode == 1
    assert "HEGEMONY_DEMO_HOST_ADDRESS must be" in result.stderr
    assert not (sandbox.checkout / "deploy/compose/.local/demo.env").exists()


@pytest.mark.parametrize(
    "address", ["10.0.0.1", "255.255.255.254", "Demo-01.Lab.example", "router1"]
)
def test_a_usable_host_address_is_accepted(sandbox: Sandbox, address: str) -> None:
    result = sandbox.run("--no-up", "--host-address", address)
    assert result.returncode == 0, result.stderr
    assert _local_env(sandbox)["HEGEMONY_DEMO_HOST_ADDRESS"] == address


def test_the_link_follows_a_ui_port_from_the_environment(sandbox: Sandbox) -> None:
    result = sandbox.run("--no-up", "--host-address", "192.168.1.50", UI_PORT="9090")
    assert result.returncode == 0, result.stderr
    assert _local_env(sandbox)["HEGEMONY_API_EXTERNAL_URL"] == "http://192.168.1.50:9090/api"
    assert "192.168.1.50:9090/api" in result.stderr


def test_the_api_takes_the_link_address_from_the_recorded_settings() -> None:
    overlay = (ROOT / "deploy/compose/docker-compose.demo.yml").read_text()
    assert "HEGEMONY_API_EXTERNAL_URL: ${HEGEMONY_API_EXTERNAL_URL:-}" in overlay


def test_tokens_never_reach_the_output(sandbox: Sandbox) -> None:
    token = "ghp_" + "x" * 36
    result = sandbox.run("--no-up", HEGEMONY_GIT_TOKEN=token, HEGEMONY_GHCR_TOKEN=token)
    assert result.returncode == 0, result.stderr
    assert token not in result.stdout + result.stderr
    assert token not in (sandbox.checkout / "deploy/compose/.local/demo.env").read_text()


def _bare_repo(source: Path, dest: Path, tag: str | None = None) -> str:
    _git(source, "init", "-q", "-b", "main")
    _git(source, "add", "-A")
    _git(source, "commit", "-q", "-m", "init")
    if tag:
        _git(source, "tag", tag)
    _git(source.parent, "clone", "-q", "--bare", str(source), str(dest))
    return f"file://{dest}"


def _piped_install(
    sandbox: Sandbox, *args: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """`curl ... | sh -s -- args`, cloning the demo and the platform from local repositories."""
    demo_repo = sandbox.root / "demo.git"
    if not demo_repo.exists():  # set up once; a second install reuses them
        _bare_repo(sandbox.checkout, demo_repo)
        platform_url = _bare_repo(sandbox.platform, sandbox.root / "platform.git", "v1.0.0-rc.1")
        pin = sandbox.checkout / "platform.env"
        pin.write_text(
            pin.read_text().replace("https://github.com/hegemony-sh/hegemony.git", platform_url)
        )
        _git(sandbox.checkout, "commit", "-qam", "point the pin at the local platform")
        _git(sandbox.checkout, "push", "-q", str(demo_repo), "main")
    demo_url = f"file://{demo_repo}"
    env = dict(sandbox.env)
    del env["HEGEMONY_PLATFORM_DIR"]
    script = (sandbox.checkout / "install.sh").read_text()
    return subprocess.run(
        ["sh", "-s", "--", *args],
        input=script,
        cwd=cwd or sandbox.root,
        env={**env, "HEGEMONY_DEMO_REPO": demo_url, "HEGEMONY_DEMO_REF": "main"},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_piped_install_clones_the_demo_and_the_pinned_platform(sandbox: Sandbox) -> None:
    result = _piped_install(sandbox, "--no-up", "--dir", "target")
    assert result.returncode == 0, result.stderr
    target = sandbox.root / "target"
    assert (target / "demo" / "install.sh").is_file()
    assert (target / "platform" / ".hegemony-demo-clone").is_file()
    local = (target / "demo/deploy/compose/.local/demo.env").read_text()
    assert f"HEGEMONY_PLATFORM_DIR={target / 'platform'}" in local
    # The installer created the directory, so ./demo uninstall may remove it.
    assert (target / ".hegemony-demo").read_text() == "created=1\n"


def test_dir_from_a_checkout_installs_there_instead_of_using_the_checkout(
    sandbox: Sandbox,
) -> None:
    assert _piped_install(sandbox, "--no-up", "--dir", "first").returncode == 0  # the repos
    env = {k: v for k, v in sandbox.env.items() if k != "HEGEMONY_PLATFORM_DIR"}
    result = subprocess.run(
        ["sh", str(sandbox.checkout / "install.sh"), "--no-up", "--dir", "target"],
        cwd=sandbox.root,
        env={**env, "HEGEMONY_DEMO_REPO": f"file://{sandbox.root / 'demo.git'}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    target = sandbox.root / "target"
    assert (target / "demo" / ".hegemony-demo-clone").is_file()
    assert (target / "install.log").is_file()
    assert not (sandbox.checkout / "deploy/compose/.local/demo.env").exists()


def test_without_a_terminal_it_installs_into_hegemony_demo_here(sandbox: Sandbox) -> None:
    here = sandbox.root / "here"
    here.mkdir()
    result = _piped_install(sandbox, "--no-up", cwd=here)
    assert result.returncode == 0, result.stderr
    target = here / "hegemony-demo"
    assert (target / "demo" / "install.sh").is_file()
    assert (target / "platform" / ".hegemony-demo-clone").is_file()
    assert (target / ".hegemony-demo").read_text() == "created=1\n"
    assert sorted(path.name for path in here.iterdir()) == ["hegemony-demo"]
    assert "Install into" not in result.stdout, "off a terminal it asks nothing"


def test_dir_is_used_exactly_as_given(sandbox: Sandbox) -> None:
    here = sandbox.root / "here"
    here.mkdir()
    result = _piped_install(sandbox, "--no-up", "--dir", ".", cwd=here)
    assert result.returncode == 0, result.stderr
    assert (here / "demo" / "install.sh").is_file()
    assert (here / ".hegemony-demo").read_text() == "created=0\n"


def test_the_log_has_every_step_but_no_password(sandbox: Sandbox) -> None:
    result = _piped_install(sandbox, "--no-up", "--dir", "target")
    assert result.returncode == 0, result.stderr
    target = sandbox.root / "target"
    log = (target / "install.log").read_text()
    for line in ("[1/3] Checking this machine", "[2/3] Getting the demo", "[3/3] Configuring"):
        assert line in log
    assert "Directory:" in log, "the plan is in the log"
    local = (target / "demo/deploy/compose/.local/demo.env").read_text()
    secrets = [line.split("=", 1)[1] for line in local.splitlines() if "PASSWORD=" in line]
    assert secrets
    for secret in secrets:
        assert secret not in log


def test_the_plan_says_when_the_ui_listens_beyond_this_machine(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight")
    assert "on 127.0.0.1 only" in result.stdout
    result = sandbox.run("--preflight", "--host-address", "192.168.1.50")
    assert "8080 (web UI) on every interface" in result.stdout
    assert "http://192.168.1.50:8080" in result.stdout
    # A kept address counts too, until it is turned off.
    assert sandbox.run("--no-up", "--host-address", "192.168.1.50").returncode == 0
    assert "8080 (web UI) on every interface" in sandbox.run("--preflight").stdout
    result = sandbox.run("--preflight", "--host-address", "off")
    assert "on 127.0.0.1 only" in result.stdout


def test_the_plan_names_where_the_platform_goes(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight")
    assert f"Platform at: {sandbox.platform}" in result.stdout
    env = dict(sandbox.env)
    del env["HEGEMONY_PLATFORM_DIR"]
    sandbox.env = env
    result = sandbox.run("--preflight")
    assert (
        f"Platform at: {sandbox.checkout.parent}/hegemony (beside this checkout)" in result.stdout
    )


def test_the_steps_are_numbered(sandbox: Sandbox) -> None:
    result = sandbox.run("--preflight")
    assert "[hegemony-demo] [1/12] Checking this machine ..." in result.stdout
    result = sandbox.run("--no-up")
    assert "[hegemony-demo] [3/3] Configuring ..." in result.stdout


def test_a_platform_directory_it_did_not_create_is_left_alone(sandbox: Sandbox) -> None:
    env = dict(sandbox.env)
    del env["HEGEMONY_PLATFORM_DIR"]
    sandbox.env = env
    foreign = sandbox.checkout.parent / "hegemony"
    foreign.mkdir()
    result = sandbox.run("--no-up")
    assert result.returncode == 1
    assert "was not created by this installer" in result.stderr


# ------------------------------------------------------------------- ./demo


def _demo(sandbox: Sandbox, root: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "demo"), *args],
        cwd=root,
        env={**sandbox.env, "FAKE_LOG": str(sandbox.root / "docker.log"), **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_demo_deletes_nothing_off_a_terminal_without_yes(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    for command in ("reset", "uninstall"):
        result = _demo(sandbox, sandbox.checkout, command)
        assert result.returncode == 1
        assert "run it again with -y" in result.stderr
    assert not (sandbox.root / "docker.log").exists()


def test_demo_password_is_empty_before_the_settings_exist(sandbox: Sandbox) -> None:
    # An install that stopped before writing the local settings.
    result = _demo(sandbox, sandbox.checkout, "password")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_demo_down_keeps_the_data_and_reset_deletes_it(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    assert _demo(sandbox, sandbox.checkout, "down").returncode == 0
    assert _demo(sandbox, sandbox.checkout, "reset", "-y").returncode == 0
    calls = (sandbox.root / "docker.log").read_text().splitlines()
    downs = [call for call in calls if " down" in call]
    assert len(downs) == 4, calls
    assert not any("--volumes" in call for call in downs[:2])
    assert all("down --volumes --remove-orphans" in call for call in downs[2:])
    assert any("hegemony-lab" in call for call in downs[2:])


def test_uninstall_removes_only_what_the_installer_made(sandbox: Sandbox) -> None:
    here = sandbox.root / "here"
    here.mkdir()
    (here / "notes.txt").write_text("mine\n")
    assert _piped_install(sandbox, "--no-up", "--dir", ".", cwd=here).returncode == 0
    result = _demo(sandbox, here / "demo", "uninstall", "--yes")
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in here.iterdir()) == ["notes.txt"]
    assert f"leave it with: cd {here}" in result.stdout
    calls = (sandbox.root / "docker.log").read_text()
    assert calls.count("down --volumes --remove-orphans --rmi all") == 2, calls


def test_uninstall_cleans_up_an_install_that_stopped_before_configuring(
    sandbox: Sandbox,
) -> None:
    here = sandbox.root / "here"
    here.mkdir()
    (here / "notes.txt").write_text("mine\n")
    assert _piped_install(sandbox, "--no-up", "--dir", ".", cwd=here).returncode == 0
    (here / "demo/deploy/compose/.local/demo.env").unlink()
    result = _demo(sandbox, here / "demo", "uninstall", "--yes")
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in here.iterdir()) == ["notes.txt"]
    assert not (sandbox.root / "docker.log").exists(), "nothing was started, so nothing to stop"
    assert "images" in result.stderr and "stay" in result.stderr


def test_uninstall_deletes_nothing_when_the_settings_went_but_the_containers_stayed(
    sandbox: Sandbox,
) -> None:
    here = sandbox.root / "here"
    here.mkdir()
    assert _piped_install(sandbox, "--no-up", "--dir", ".", cwd=here).returncode == 0
    (here / "demo/deploy/compose/.local/demo.env").unlink()
    before = sorted(path.name for path in here.iterdir())
    for left in ({"FAKE_CONTAINERS": "abc123"}, {"FAKE_VOLUMES": "hegemony-demo_db"}):
        result = _demo(sandbox, here / "demo", "uninstall", "--yes", **left)
        assert result.returncode == 1, left
        assert "docker compose -p hegemony-demo down --volumes" in result.stderr
        assert sorted(path.name for path in here.iterdir()) == before
    # Docker cannot answer: nothing is deleted either.
    result = _demo(sandbox, here / "demo", "uninstall", "--yes", FAKE_DOCKER_DOWN="1")
    assert result.returncode == 1
    assert "cannot ask Docker" in result.stderr
    assert sorted(path.name for path in here.iterdir()) == before


def test_uninstall_of_an_unconfigured_checkout_claims_no_images_deleted(
    sandbox: Sandbox,
) -> None:
    # A checkout someone cloned, never installed: no settings, no marker.
    result = _demo(sandbox, sandbox.checkout, "uninstall", "--yes")
    assert result.returncode == 0, result.stderr
    assert "images deleted" not in result.stdout + result.stderr
    assert "No containers or data of the demo in Docker; its images, if any, stay" in result.stdout
    assert (sandbox.checkout / "install.sh").is_file()


def test_uninstall_keeps_a_demo_checkout_it_did_not_clone(sandbox: Sandbox) -> None:
    assert _piped_install(sandbox, "--no-up", "--dir", "target").returncode == 0
    target = sandbox.root / "target"
    # Make the checkout look like someone's own clone that an install reused.
    (target / "demo" / ".hegemony-demo-clone").unlink()
    (target / "demo" / "my-notes.txt").write_text("mine\n")
    assert _piped_install(sandbox, "--no-up", "--dir", "target").returncode == 0
    assert not (target / "demo" / ".hegemony-demo-clone").exists(), "a reused clone stays unmarked"
    result = _demo(sandbox, target / "demo", "uninstall", "-y")
    assert result.returncode == 0, result.stderr
    assert (target / "demo" / "my-notes.txt").read_text() == "mine\n"
    assert not (target / "platform").exists()
    assert "did not clone it" in result.stdout


def test_uninstall_keeps_a_marked_platform_checkout_elsewhere(sandbox: Sandbox) -> None:
    assert _piped_install(sandbox, "--no-up", "--dir", "target").returncode == 0
    target = sandbox.root / "target"
    # Another install's platform clone, named in this install's settings.
    elsewhere = sandbox.root / "other" / "platform"
    elsewhere.mkdir(parents=True)
    (elsewhere / ".hegemony-demo-clone").touch()
    local = target / "demo/deploy/compose/.local/demo.env"
    local.write_text(local.read_text().replace(f"={target / 'platform'}", f"={elsewhere}"))
    result = _demo(sandbox, target / "demo", "uninstall", "-y")
    assert result.returncode == 0, result.stderr
    assert (elsewhere / ".hegemony-demo-clone").exists()
    assert str(elsewhere) not in result.stdout.split("Delete all of this?")[0]


def test_uninstall_removes_a_directory_it_created(sandbox: Sandbox) -> None:
    assert _piped_install(sandbox, "--no-up", "--dir", "target").returncode == 0
    target = sandbox.root / "target"
    assert _demo(sandbox, target / "demo", "uninstall", "-y").returncode == 0
    assert not target.exists()


def test_uninstall_keeps_a_checkout_it_did_not_create(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    result = _demo(sandbox, sandbox.checkout, "uninstall", "-y")
    assert result.returncode == 0, result.stderr
    assert (sandbox.checkout / "install.sh").is_file()
    assert "did not clone it" in result.stdout
    assert "--rmi all" in (sandbox.root / "docker.log").read_text()


# --------------------------------------------------------------- progress


def _progress(kind: str, output: str, tmp_path: Path) -> str:
    out = tmp_path / "out.txt"
    out.write_text(output)
    return subprocess.run(
        ["bash", "-c", f'source "{ROOT}/deploy/compose/ui.sh"; ui_progress_of {kind} "{out}"'],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_progress_counts_pulled_images(tmp_path: Path) -> None:
    output = "postgres Pulling\nminio Pulling\nui Pulling\nminio Pulled\npostgres Pulled\n"
    assert _progress("pull", output, tmp_path) == "2 3"


def test_progress_does_not_count_image_layers_as_images(tmp_path: Path) -> None:
    output = (
        "postgres Pulling\n070eb51debd9 Pulling fs layer\n070eb51debd9 Download complete\n"
        "070eb51debd9 Pull complete\npostgres Pulled\n"
    )
    assert _progress("pull", output, tmp_path) == "1 1"


def test_progress_counts_only_finished_build_steps(tmp_path: Path) -> None:
    # A step's header comes when it starts; only DONE or CACHED finish it.
    output = (
        "#5 [api 1/4] FROM base\n#6 [worker 1/2] FROM base\n"
        "#7 [api 3/4] RUN pip install\n#8 [worker 2/2] COPY . .\n#7 DONE 2.1s\n"
    )
    assert _progress("build", output, tmp_path) == "1 6"
    output += (
        "#5 CACHED\n#6 DONE 0.1s\n#7 DONE 2.1s\n#4 [internal] load .dockerignore\n#4 DONE 0.0s\n"
    )
    assert _progress("build", output, tmp_path) == "3 6"


def test_progress_counts_the_stages_of_a_multi_stage_build(tmp_path: Path) -> None:
    output = (
        "#5 [api builder 1/3] FROM python\n#5 DONE 1.0s\n"
        "#6 [api stage-1 1/2] FROM python\n#6 CACHED\n#7 [api builder 2/3] RUN make\n"
    )
    assert _progress("build", output, tmp_path) == "2 5"


def test_progress_is_zero_for_output_it_cannot_read(tmp_path: Path) -> None:
    assert _progress("pull", "something else\n", tmp_path) == "0 0"
    assert _progress("build", "", tmp_path) == "0 0"


def test_ctrl_c_stops_the_command_and_keeps_its_output(tmp_path: Path) -> None:
    log, pidfile, tmp = tmp_path / "up.log", tmp_path / "pid", tmp_path / "tmp"
    tmp.mkdir()
    command = f'echo $$ >"{pidfile}"; echo started; exec sleep 30'
    controller, terminal = pty.openpty()
    with subprocess.Popen(
        [
            "bash",
            "-c",
            f'source "{ROOT}/deploy/compose/ui.sh"; '
            f"ui_run build \"Building\" bash -c '{command}'; echo not-reached",
        ],
        env={**os.environ, "HEGEMONY_DEMO_LOG": str(log), "TERM": "xterm", "TMPDIR": str(tmp)},
        stdin=subprocess.DEVNULL,
        stdout=terminal,
        stderr=terminal,
    ) as process:
        os.close(terminal)
        for _ in range(200):  # until the command runs
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.05)
        time.sleep(0.3)  # into the polling loop
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 130
    os.close(controller)
    child = int(pidfile.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    assert "started" in log.read_text()
    assert list(tmp.iterdir()) == [], "no temporary file is left"


def test_ctrl_c_off_a_terminal_keeps_the_output_and_no_temporary_file(tmp_path: Path) -> None:
    log, pidfile, tmp = tmp_path / "up.log", tmp_path / "pid", tmp_path / "tmp"
    tmp.mkdir()
    command = f'echo $$ >"{pidfile}"; echo started; exec sleep 30'
    with subprocess.Popen(
        [
            "bash",
            "-c",
            f'source "{ROOT}/deploy/compose/ui.sh"; '
            f"ui_run build \"Building\" bash -c '{command}'; echo not-reached",
        ],
        env={**os.environ, "HEGEMONY_DEMO_LOG": str(log), "NO_COLOR": "1", "TMPDIR": str(tmp)},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,  # its own process group, as a terminal's Ctrl-C reaches
    ) as process:
        for _ in range(200):  # until the command runs
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=10) == 130
        assert process.stdout is not None
        assert b"not-reached" not in process.stdout.read()
    assert "started" in log.read_text()
    assert list(tmp.iterdir()) == [], "no temporary file is left"


def test_a_failing_command_keeps_its_status_and_its_output_in_the_log(tmp_path: Path) -> None:
    log = tmp_path / "up.log"
    result = subprocess.run(
        ["bash", "-c", f'set -euo pipefail; source "{ROOT}/deploy/compose/ui.sh"; '
         'ui_run build "Building" bash -c "echo boom; exit 3" || echo "status=$?"'],
        env={**os.environ, "HEGEMONY_DEMO_LOG": str(log), "NO_COLOR": "1"},
        capture_output=True,
        text=True,
    )  # fmt: skip
    assert "status=3" in result.stdout
    assert "boom" in log.read_text()


# ----------------------------------------------------------------- compose.sh


def _compose(sandbox: Sandbox, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(sandbox.checkout / "deploy/compose/compose.sh"), *args],
        env={**sandbox.env, "FAKE_LOG": str(sandbox.root / "docker.log"), **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_compose_needs_the_install(sandbox: Sandbox) -> None:
    result = _compose(sandbox, "ps")
    assert result.returncode == 1
    assert "run install.sh" in result.stderr


def test_compose_layers_platform_then_demo_files(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    result = _compose(sandbox, "ps")
    assert result.returncode == 0, result.stderr
    call = (sandbox.root / "docker.log").read_text().split()
    files = [call[i + 1] for i, arg in enumerate(call) if arg == "-f"]
    assert [Path(f).name for f in files] == [
        "docker-compose.prod.yml",
        "docker-compose.auth.yml",
        "docker-compose.s3.yml",
        "docker-compose.openbao-internal.yml",
        "docker-compose.dind.yml",
        "docker-compose.registry.yml",
        "docker-compose.demo.yml",
    ]
    env_files = [call[i + 1] for i, arg in enumerate(call) if arg == "--env-file"]
    assert [Path(f).name for f in env_files] == [".env.demo", "demo.env", "demo.env"]
    assert call[-1] == "ps"


def test_compose_builds_from_anywhere(sandbox: Sandbox, tmp_path: Path) -> None:
    """Bake reads only under the working directory unless told otherwise.

    install.sh --dir puts the checkout anywhere, and the build's Dockerfile and
    contexts are in it, so compose.sh lifts Bake's file check wherever the
    shell stands.
    """
    assert sandbox.run("--no-up").returncode == 0
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = subprocess.run(
        ["bash", str(sandbox.checkout / "deploy/compose/compose.sh"), "build"],
        env={**sandbox.env, "FAKE_BAKE_FS": str(sandbox.root / "bake-fs")},
        cwd=elsewhere,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert (sandbox.root / "bake-fs").read_text().strip() == "0"


def _local_build_platform(sandbox: Sandbox) -> None:
    """The platform's build file and the plugin repositories beside it."""
    compose = sandbox.platform / "deploy" / "compose"
    (compose / "docker-compose.prod-local.yml").write_text("services: {}\n")
    for plugins in ("inventory", "notification", "secret", "step"):
        (sandbox.platform.parent / f"hegemony-{plugins}-plugins").mkdir()


def _compose_call(sandbox: Sandbox) -> list[str]:
    return (sandbox.root / "docker.log").read_text().splitlines()[-1].split()


def test_compose_local_build_adds_the_platform_build_file(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    result = _compose(sandbox, "ps", HEGEMONY_PLATFORM_BUILD="local")
    assert result.returncode == 0, result.stderr
    call = _compose_call(sandbox)
    assert call[0] == "tag=local"
    files = [Path(call[i + 1]).name for i, arg in enumerate(call) if arg == "-f"]
    assert files[:2] == ["docker-compose.prod.yml", "docker-compose.prod-local.yml"]
    assert files[-1] == "docker-compose.demo.yml"


def test_compose_release_build_runs_the_pinned_images(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    result = _compose(sandbox, "ps")
    assert result.returncode == 0, result.stderr
    call = _compose_call(sandbox)
    assert call[0] == "tag=1.0.0-rc.1"
    assert not any(arg.endswith("docker-compose.prod-local.yml") for arg in call)


def test_compose_follows_the_recorded_local_build(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(local.read_text() + "HEGEMONY_PLATFORM_BUILD=local\n")
    result = _compose(sandbox, "logs")
    assert result.returncode == 0, result.stderr
    assert _compose_call(sandbox)[0] == "tag=local"


def test_compose_follows_the_recorded_local_checkout(sandbox: Sandbox, tmp_path: Path) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    other = tmp_path / "work2" / "hegemony"
    (other / "deploy/compose").mkdir(parents=True)
    (other / "deploy/compose/docker-compose.prod.yml").write_text("services: {}\n")
    (other / "deploy/compose/docker-compose.prod-local.yml").write_text("services: {}\n")
    for plugins in ("inventory", "notification", "secret", "step"):
        (other.parent / f"hegemony-{plugins}-plugins").mkdir()
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(
        local.read_text() + f"HEGEMONY_PLATFORM_BUILD=local\nHEGEMONY_PLATFORM_BUILD_DIR={other}\n"
    )
    env = {k: v for k, v in sandbox.env.items() if k != "HEGEMONY_PLATFORM_DIR"}
    result = subprocess.run(
        ["bash", str(sandbox.checkout / "deploy/compose/compose.sh"), "logs"],
        env={**env, "FAKE_LOG": str(sandbox.root / "docker.log")},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    files = [a for a in _compose_call(sandbox) if a.endswith(".yml")]
    assert files[0] == str(other / "deploy/compose/docker-compose.prod.yml")


def test_compose_local_build_needs_the_plugin_repositories(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    (sandbox.platform / "deploy/compose/docker-compose.prod-local.yml").write_text("{}\n")
    result = _compose(sandbox, "ps", HEGEMONY_PLATFORM_BUILD="local")
    assert result.returncode == 1
    assert "hegemony-inventory-plugins" in result.stderr
    assert "git clone" in result.stderr


def test_compose_local_build_needs_the_platform_build_file(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    result = _compose(sandbox, "ps", HEGEMONY_PLATFORM_BUILD="local")
    assert result.returncode == 1
    assert "docker-compose.prod-local.yml" in result.stderr


def test_compose_refuses_an_unknown_build(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    result = _compose(sandbox, "ps", HEGEMONY_PLATFORM_BUILD="nightly")
    assert result.returncode == 1
    assert "unknown HEGEMONY_PLATFORM_BUILD" in result.stderr


@pytest.mark.parametrize("build", ["local", "release"])
def test_up_records_the_build_for_the_other_tasks(sandbox: Sandbox, build: str) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(local.read_text() + "HEGEMONY_PLATFORM_BUILD=local\n")
    before = _local_env(sandbox)
    # The lab is not in the sandbox, so up.sh stops right after recording.
    subprocess.run(
        ["bash", str(sandbox.checkout / "deploy/compose/up.sh")],
        env={**sandbox.env, "HEGEMONY_PLATFORM_BUILD": build},
        capture_output=True,
        text=True,
        timeout=60,
    )
    after = _local_env(sandbox)
    assert after.get("HEGEMONY_PLATFORM_BUILD") == ("local" if build == "local" else None)
    expected_dir = str(sandbox.platform.resolve()) if build == "local" else None
    assert after.get("HEGEMONY_PLATFORM_BUILD_DIR") == expected_dir
    before.pop("HEGEMONY_PLATFORM_BUILD")
    after.pop("HEGEMONY_PLATFORM_BUILD", None)
    after.pop("HEGEMONY_PLATFORM_BUILD_DIR", None)
    assert after == before
    assert stat.S_IMODE(local.stat().st_mode) == 0o600
    assert local.read_text().count("HEGEMONY_PLATFORM_BUILD=") <= 1
    assert local.read_text().count("HEGEMONY_PLATFORM_BUILD_DIR=") <= 1


def _up(sandbox: Sandbox, **env: str) -> subprocess.CompletedProcess[str]:
    # The lab is not in the sandbox, so up.sh stops right after recording.
    return subprocess.run(
        ["bash", str(sandbox.checkout / "deploy/compose/up.sh")],
        env={**sandbox.env, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_up_keeps_the_recorded_checkout_on_the_next_local_build(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    _up(sandbox, HEGEMONY_PLATFORM_BUILD="local")
    recorded = _local_env(sandbox)["HEGEMONY_PLATFORM_BUILD_DIR"]
    env = {k: v for k, v in sandbox.env.items() if k != "HEGEMONY_PLATFORM_DIR"}
    sandbox.env = env
    _up(sandbox, HEGEMONY_PLATFORM_BUILD="local")
    assert _local_env(sandbox)["HEGEMONY_PLATFORM_BUILD_DIR"] == recorded


def test_up_records_the_fallback_checkout_of_a_local_build(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    _local_build_platform(sandbox)
    sandbox.env = {k: v for k, v in sandbox.env.items() if k != "HEGEMONY_PLATFORM_DIR"}
    _up(sandbox, HEGEMONY_PLATFORM_BUILD="local")
    recorded = _local_env(sandbox)
    assert recorded["HEGEMONY_PLATFORM_BUILD_DIR"] == str(sandbox.platform.resolve())


def test_a_reinstall_keeps_the_recorded_build(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(
        local.read_text()
        + "HEGEMONY_PLATFORM_BUILD=local\nHEGEMONY_PLATFORM_BUILD_DIR=/x/hegemony\n"
    )
    assert sandbox.run("--no-up").returncode == 0
    recorded = _local_env(sandbox)
    assert recorded["HEGEMONY_PLATFORM_BUILD"] == "local"
    assert recorded["HEGEMONY_PLATFORM_BUILD_DIR"] == "/x/hegemony"
    assert local.read_text().count("HEGEMONY_PLATFORM_BUILD=") == 1


def test_up_changes_nothing_when_the_local_build_cannot_start(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    before = local.read_text()
    # No docker-compose.prod-local.yml and no plugin repositories.
    result = _up(sandbox, HEGEMONY_PLATFORM_BUILD="local")
    assert result.returncode == 1
    assert "nothing was changed" in result.stderr
    assert local.read_text() == before


def test_up_builds_the_platform_before_the_demo_images() -> None:
    up = (ROOT / "deploy/compose/up.sh").read_text()
    platform_build = up.index("build api worker scheduler ui")
    assert platform_build < up.index('"$compose" --progress plain build api worker \\\n')
    line_before = up.rindex("\n", 0, up.rindex("\n", 0, platform_build))
    assert "HEGEMONY_DEMO_OVERLAYS=none" in up[line_before:platform_build]


def test_compose_gives_an_older_install_a_registry_token_key(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(
        "".join(
            line
            for line in local.read_text().splitlines(keepends=True)
            if not line.startswith("HEGEMONY_REGISTRY_TOKEN_KEY=")
        )
    )
    result = _compose(sandbox, "ps")
    assert result.returncode == 0, result.stderr
    key = _local_env(sandbox)["HEGEMONY_REGISTRY_TOKEN_KEY"]
    assert len(key) == 64
    assert key not in result.stdout + result.stderr
    assert stat.S_IMODE(local.stat().st_mode) == 0o600


def test_compose_refuses_the_placeholder(sandbox: Sandbox) -> None:
    assert sandbox.run("--no-up").returncode == 0
    local = sandbox.checkout / "deploy/compose/.local/demo.env"
    local.write_text(
        "\n".join(
            line
            for line in local.read_text().splitlines()
            if not line.startswith("HEGEMONY_PLATFORM_VERSION")
        )
        + "\n"
    )
    env = {k: v for k, v in sandbox.env.items() if k != "HEGEMONY_PLATFORM_VERSION"}
    sandbox.env = env
    if "placeholder-" not in (sandbox.checkout / "platform.env").read_text():
        pytest.skip("platform.env pins a release")
    result = _compose(sandbox, "ps")
    assert result.returncode == 1
    assert "pins no platform release yet" in result.stderr


@pytest.mark.skipif(
    not os.environ.get("HEGEMONY_TEST_PLATFORM_DIR"),
    reason="set HEGEMONY_TEST_PLATFORM_DIR to a platform checkout to render the full stack",
)
@pytest.mark.parametrize("build", ["release", "local"])
def test_the_full_stack_renders_against_a_platform_checkout(sandbox: Sandbox, build: str) -> None:
    real_docker = shutil.which("docker", path=os.environ.get("PATH"))
    assert real_docker
    (sandbox.bin / "docker").unlink()
    (sandbox.bin / "docker").symlink_to(real_docker)
    platform = os.environ["HEGEMONY_TEST_PLATFORM_DIR"]
    assert (
        sandbox.run(
            "--no-up", HEGEMONY_PLATFORM_DIR=platform, HEGEMONY_SKIP_RESOURCE_CHECKS="1"
        ).returncode
        == 0
    )
    env = {"HEGEMONY_PLATFORM_DIR": platform, "HEGEMONY_PLATFORM_BUILD": build}
    result = _compose(sandbox, "config", "--format", "json", **env)
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    tag = "local" if build == "local" else "1.0.0-rc.1"
    for name in ("api", "worker"):
        assert services[name]["image"] == f"hegemony-demo-{name}:{tag}"
        base = services[name]["build"]["args"]["BASE_IMAGE"]
        assert base == f"ghcr.io/hegemony-sh/hegemony/{name}:{tag}"
    for name in ("scheduler", "ui"):
        assert services[name]["image"] == f"ghcr.io/hegemony-sh/hegemony/{name}:{tag}"
        assert ("build" in services[name]) == (build == "local")
    # Without the demo overlay, the local build makes the platform's own images.
    platform_only = _compose(
        sandbox, "config", "--format", "json", HEGEMONY_DEMO_OVERLAYS="none", **env
    )
    assert platform_only.returncode == 0, platform_only.stderr
    api = json.loads(platform_only.stdout)["services"]["api"]
    assert api["image"] == f"ghcr.io/hegemony-sh/hegemony/api:{tag}"
    assert ("build" in api) == (build == "local")


@pytest.mark.skipif(
    not os.environ.get("HEGEMONY_TEST_PLATFORM_DIR"),
    reason="set HEGEMONY_TEST_PLATFORM_DIR to a platform checkout to render the full stack",
)
@pytest.mark.parametrize("address", ["", "192.168.1.50"])
def test_the_host_address_reaches_the_api_and_the_ui_port(sandbox: Sandbox, address: str) -> None:
    real_docker = shutil.which("docker", path=os.environ.get("PATH"))
    assert real_docker
    (sandbox.bin / "docker").unlink()
    (sandbox.bin / "docker").symlink_to(real_docker)
    platform = os.environ["HEGEMONY_TEST_PLATFORM_DIR"]
    extra = ["--host-address", address] if address else []
    installed = sandbox.run(
        "--no-up", *extra, HEGEMONY_PLATFORM_DIR=platform, HEGEMONY_SKIP_RESOURCE_CHECKS="1"
    )
    assert installed.returncode == 0, installed.stderr
    result = _compose(sandbox, "config", "--format", "json", HEGEMONY_PLATFORM_DIR=platform)
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    expected = f"http://{address}:8080/api" if address else ""
    assert services["api"]["environment"]["HEGEMONY_API_EXTERNAL_URL"] == expected
    [port] = [p for p in services["ui"]["ports"] if str(p.get("published")) == "8080"]
    assert port["host_ip"] == (ALL_INTERFACES if address else "127.0.0.1")


# Like Docker Compose: `up --wait` fails on any container that has exited,
# even with code 0, so it must never wait on the one-shot gitea-seed.
FAKE_LAB_DOCKER = """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *" config --services") printf 'gitea\\ngitea-seed\\nrouter\\n' ;;
  *" up "*--wait*router) ;;
  *" up "*--wait*) echo "container hegemony-lab-gitea-seed-1 exited (0)"; exit 1 ;;
  *" up -d --quiet-pull gitea-seed") ;;
  *" wait gitea-seed") echo "${FAKE_SEED_EXIT:-0}"; exit "${FAKE_SEED_EXIT:-0}" ;;
  *) echo "unexpected: $*"; exit 2 ;;
esac
"""


def _lab_up(sandbox: Sandbox, **env: str) -> subprocess.CompletedProcess[str]:
    lab = sandbox.checkout / "deploy" / "lab"
    shutil.copy2(ROOT / "deploy/lab/up.sh", lab / "up.sh")
    for stub in ("fetch-inventory.sh", "check.sh"):
        (lab / stub).write_text("#!/bin/sh\nexit 0\n")
        (lab / stub).chmod(0o755)
    (sandbox.bin / "docker").write_text(FAKE_LAB_DOCKER)
    return subprocess.run(
        ["bash", str(lab / "up.sh")],
        cwd=sandbox.checkout,
        env={**sandbox.env, "FAKE_LOG": str(sandbox.root / "docker.log"), **env},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_lab_up_does_not_wait_on_the_seed_and_reads_its_exit_code(sandbox: Sandbox) -> None:
    result = _lab_up(sandbox)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Starting failed" not in result.stdout + result.stderr
    calls = (sandbox.root / "docker.log").read_text().splitlines()
    assert any(c.endswith("wait gitea-seed") for c in calls)


def test_lab_up_fails_when_the_seed_fails(sandbox: Sandbox) -> None:
    result = _lab_up(sandbox, FAKE_SEED_EXIT="1")
    assert result.returncode != 0
    assert "seeding Gitea failed" in result.stdout + result.stderr
