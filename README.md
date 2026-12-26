<!--
SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>

SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Hegemony demo

[![License: AGPL-3.0-or-later](https://img.shields.io/badge/License-AGPL--3.0--or--later-blue.svg)](LICENSE)
[![Check](https://github.com/hegemony-sh/hegemony-demo/actions/workflows/check.yml/badge.svg?branch=main&event=push)](https://github.com/hegemony-sh/hegemony-demo/actions/workflows/check.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/hegemony-sh/hegemony-demo/badge)](https://scorecard.dev/viewer/?uri=github.com/hegemony-sh/hegemony-demo)

[Website](https://hegemony.sh/) · [Walkthrough](docs/walkthrough.md) ·
[Lab map](docs/_generated/topology.md) · [Troubleshooting](docs/troubleshooting.md) ·
[Demo inventory](https://github.com/hegemony-sh/hegemony-demo-inventory)

A small, self-contained demo of [Hegemony](https://hegemony.sh/),
the network automation platform. One command starts the platform on your
machine next to a small lab: a fictional operator's network of simulated
routers and servers, a Git server and a mail sink. Five short stories show
what Hegemony is for: changes that need a second pair of eyes, long runs that
survive a restart, many customers on one platform, OpenTofu with approvals,
and Ansible backups into Git.

The operator is **Amphictyon Networks**, which runs the network for the
city-states of ancient Greece. It has 4 organizations, 7 users, 6 sites and 15
devices. Its lab runs 6 routers (one of them the upstream provider)
and 2 servers, drawn in [the lab map](docs/_generated/topology.md), which the
running demo also shows at <http://localhost:3000/netops/lab>. All names,
addresses and credentials are made up for the demo.

## Requirements

| | |
| --- | --- |
| System | Linux on x86-64, or macOS on an Intel Mac with Docker Desktop. On Windows, use WSL 2, with Docker Desktop's WSL integration turned on for your distribution (Settings > Resources > WSL integration). The images are built for x86-64 only: ARM64 hosts and Apple Silicon Macs are not supported. |
| Docker | Docker Engine or Docker Desktop with the Compose plugin 2.24 or newer |
| Memory | 8 GiB for Docker (6 GiB at least) |
| Disk | 25 GiB free for Docker images and data (15 GiB at least) |
| Tools | `git`, `curl`, `bash`. [`task`](https://taskfile.dev) is optional; `./demo` covers the day-to-day commands without it. |
| Ports | 8080, 8081, 8025, 9000, 3000 and 8182 free on 127.0.0.1 |

The installer checks all of this first and says what is missing.

Run the demo on a machine you use alone. Some of its containers are privileged
or have extra kernel capabilities; [SECURITY.md](SECURITY.md#what-is-in-scope)
says which and why. By default its ports bind to 127.0.0.1 only.

## Install

```sh
curl -fsSL https://hegemony.sh/install.sh | sh
```

It checks your machine and asks where to install: Enter installs into
`./hegemony-demo` in the current directory; a folder you type gets a new
`hegemony-demo` folder inside it (created if missing). It shows the plan and
asks before it changes anything. Then it downloads the images (a few GB, the
first time takes several minutes) with numbered steps and a progress bar for
downloads and builds, and writes everything, including the full command
output, to `install.log` in the install directory (run from a checkout:
`deploy/compose/.local/install.log`). It checks the result
(one PASS or FAIL line per service, the lab network, Gitea, the login server,
the UI and the mail sink, without running a flow), and prints where to log
in. `--dir <dir>` installs into exactly that directory and skips the
question (also when you run `sh install.sh` from a checkout, which otherwise
uses that checkout). `-y` skips both questions: it installs into
`./hegemony-demo` unless `--dir` names another folder. Off a terminal it asks
nothing and uses `./hegemony-demo`. To see the options first: `curl -fsSL https://hegemony.sh/install.sh | sh -s -- --help`.
To only check your machine before installing:

```sh
curl -fsSL https://hegemony.sh/install.sh | sh -s -- --preflight
```

To read the installer before running it, download it with the release's
checksums and check it first:

```sh
curl -fsSLO https://github.com/hegemony-sh/hegemony-demo/releases/latest/download/install.sh
curl -fsSLO https://github.com/hegemony-sh/hegemony-demo/releases/latest/download/SHA256SUMS
# On macOS: shasum -a 256 -c SHA256SUMS && less install.sh
sha256sum -c SHA256SUMS && less install.sh
```

The installer opens for reading only if the check passes. Once you have read
it, run `sh install.sh` (add `--help` to see its options first).

The installer installs the newest stable demo release, never a prerelease.
The demo is for trying Hegemony on one machine; for the other ways in (a
self-hosted evaluation, production), see
[Choose your path](https://hegemony.sh/docs/getting-started).

When it is done:

| What | Where |
| --- | --- |
| Hegemony | <http://localhost:8080> |
| Mail sent by the demo | <http://localhost:8025> |
| Lab console: the lab map, click a device for a logged-in terminal | <http://localhost:8182> |
| Password | printed by the installer; later `./demo password` in the demo directory |
| Keycloak admin console | <http://localhost:8081/admin/>, user `admin`; password printed by the installer, later `./demo admin-password` |

Every user has the same password, generated on your machine. The users are
listed in [the cast](docs/_generated/cast.md): `noc` runs changes, `approver`
approves them, `engineer` builds flows, `auditor` reads everything, and
`athens-admin` and `sparta-admin` each run one customer.

By default everything listens on 127.0.0.1 only (see
[Devices outside this machine](#devices-outside-this-machine) for the one
exception). The demo is for your own machine: do not expose it to a network.

## Try your first change

Open <http://localhost:8080> and log in as **`noc`** with the generated
password. Follow [A change with a second pair of eyes](docs/walkthrough.md#1-a-change-with-a-second-pair-of-eyes):
start **Announce service prefix**, then approve it as **`approver`** in a
private browser window. Inspect the before-and-after evidence and the result
in the mail sink at <http://localhost:8025>. The walkthrough includes the exact steps and expected results.

## The stories

The [45-minute walkthrough](docs/walkthrough.md) tells all five.

1. **A change with a second pair of eyes.** Request a router change as `noc`,
   approve it as `approver`, and inspect the evidence and audit trail.
2. **The run that outlives the worker.** Restart workers during a maintenance
   window and see the run resume with its pending decision and deadline intact.
3. **One standard, many cities.** Run shared standards for Athens and Sparta,
   with customer-specific settings and separate access for each city's admin.
4. **The service as code.** Use OpenTofu to plan and approve a service change,
   detect drift, and confirm that a second plan needs no changes.
5. **Every change in Git.** Use Ansible to back up router configurations to
   the lab's Gitea, committing only when something changed.

## Day to day

From the demo directory (`hegemony-demo/demo`; the platform's files are in
`hegemony-demo/platform` beside it):

| Command | What it does |
| --- | --- |
| `./demo up` | Start the demo, or start it again (safe to repeat) |
| `./demo down` | Stop it; keeps all data |
| `./demo reset` | Stop it and delete all demo data (asks first; `-y` does not); the next `./demo up` starts fresh |
| `./demo uninstall` | Delete the demo's containers, data and images, then the files the installer created (asks first) |
| `./demo status` | Show the demo's containers |
| `./demo logs api` | Follow logs (all, or the services named) |
| `./demo check` | Check the running demo; runs no flow |
| `./demo password` | Print the demo users' password |
| `./demo admin-password` | Print the Keycloak admin console's password |
| `./demo up --local` | Start with the platform built from your checkout, see [CONTRIBUTING](CONTRIBUTING.md#run-the-demo-on-an-unreleased-platform-change) |

With [`task`](https://taskfile.dev), `task up`, `task down`, `task reset`,
`task uninstall` and the rest do the same; `task --list` shows them all.
`./demo up` logs to `deploy/compose/.local/up.log`. Something not working? See
[troubleshooting](docs/troubleshooting.md).

### Devices outside this machine

The lab's routers and servers are containers on this machine. To try a step
on a real device on your network, such as a Cisco router, that device must
reach the demo too when a step hands it a download link for a repository file
(`netcli.file_download`, `shell.file_download`). By default nothing outside
this machine can: every port listens on 127.0.0.1 only.

Run the installer again with this machine's address as the device sees it:

```sh
sh install.sh --host-address 192.168.1.50
```

The links then point at `http://192.168.1.50:8080/api`, through the web UI's
proxy, and the UI port 8080 listens on every interface. That also makes the
login page reachable from your network, so do this on a trusted network only;
`task check` reports the open port. The setting is kept for later runs, and
`--host-address off` turns it off. Open the UI as <http://localhost:8080> as
before. It needs a platform release with download links.

## How it is made

Everything under `dist/` is generated from one small spec,
[`spec/basic.yaml`](spec/basic.yaml), and the story templates under
[`stories/`](stories/), by the generator in `generator/`:

```sh
uv run demo-gen           # write dist/ and docs/_generated/
uv run demo-gen --check   # fail if they are not current
```

## Versions and related repositories

[`platform.env`](platform.env) pins the platform release, the extra plugin
wheels and the inventory release. The wheels add plugins that the platform
images do not ship, such as the 1Password secret backend; the stories do not
need them. Demo releases follow the platform version:
`v1.0.0` runs platform 1.0.0, and `v1.0.0+demo.2` is a later demo fix for the
same platform. These names illustrate the release convention; available
releases are listed on the [Releases page](https://github.com/hegemony-sh/hegemony-demo/releases).
The demo release that matches the current stable platform release, and the
plugin releases that platform release was tested with, are on
[Releases](https://hegemony.sh/docs/releases) and
[Compatibility](https://hegemony.sh/docs/compatibility).

Maintainers release with the Release workflow's "Run workflow" button or by
pushing a tag, never in the GitHub web UI; see
[CONTRIBUTING](CONTRIBUTING.md#releasing).

The generator supplies the demo's organizations, users, flows and initial
inventory. The separately versioned
[demo inventory](https://github.com/hegemony-sh/hegemony-demo-inventory)
supplies Olympia's planned devices and the service catalogue. The lab copies
that pinned inventory into Gitea, and the Git inventory provider syncs it
into Hegemony. A change to that repository's `main` does not change an
already pinned demo.

See [Contributing](CONTRIBUTING.md#workflow) for generator development and
the inventory pin, and [Releasing](CONTRIBUTING.md#releasing) for the platform
and plugin pins. A larger demo
can start from this one with `extends: basic.yaml` in its own spec.

## Contributing, security and licence

- Report installation problems and request improvements through
  [GitHub Issues](https://github.com/hegemony-sh/hegemony-demo/issues).
- Read [Contributing](CONTRIBUTING.md) before opening a pull request. Commits
  follow Conventional Commits and require a DCO sign-off (`git commit -s`).
- Report vulnerabilities privately as described in [Security](SECURITY.md).
- Participation follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- Licensed under `AGPL-3.0-or-later`; see [Licensing](LICENSING.md).

The [Check workflow](https://github.com/hegemony-sh/hegemony-demo/actions/workflows/check.yml)
validates the source, generated data, pinned inventory and REUSE licensing
metadata. The [Scorecard workflow](https://github.com/hegemony-sh/hegemony-demo/actions/workflows/scorecard.yml)
checks repository and supply-chain practices after changes to `main` and
weekly. Its findings appear in the repository's code-scanning results;
they are not a security certification of the running demo.
