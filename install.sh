#!/bin/sh
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# One-command installer for the Hegemony demo:
#
#   curl -fsSL https://hegemony.sh/install.sh | sh
#
# It checks the machine, clones this demo and the platform release it pins
# (platform.env) into one directory, generates the demo password, and brings
# the stack up with deploy/compose/up.sh. Run it again to update or restart.
# `sh install.sh --help` lists the options.

set -eu
unset CDPATH 2>/dev/null || true

# Stamped to the release tag when the release workflow publishes this file;
# "main" in the repository.
INSTALLER_VERSION=main

DEMO_REPO=${HEGEMONY_DEMO_REPO:-https://github.com/hegemony-sh/hegemony-demo.git}
DEMO_REF=${HEGEMONY_DEMO_REF:-$INSTALLER_VERSION}
MIN_MEMORY_GIB=6
WANT_MEMORY_GIB=8
MIN_DISK_GIB=15
WANT_DISK_GIB=25
PORTS="8080 8081 8025 9000 3000 8182"

# ---------------------------------------------------------------- output
# Colours and symbols when stdout and stderr are terminals (emojis too with
# a UTF-8 locale); the plain "[hegemony-demo] message" lines anywhere else (a
# pipe, CI, TERM=dumb, NO_COLOR, HEGEMONY_PLAIN=1). deploy/compose/ui.sh is
# the bash twin.

FANCY=0
UTF8=0
if [ -t 1 ] && [ -t 2 ] && [ -z "${NO_COLOR:-}" ] && [ "${TERM:-dumb}" != dumb ] && [ "${HEGEMONY_PLAIN:-0}" != 1 ]; then
  FANCY=1
  case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
    *[Uu][Tt][Ff]-8* | *[Uu][Tt][Ff]8*) UTF8=1 ;;
  esac
fi
if [ "$FANCY" = 1 ]; then
  ESC=$(printf '\033')
  B="${ESC}[1m" D="${ESC}[2m" R="${ESC}[0m"
  RED="${ESC}[31m" GREEN="${ESC}[32m" YELLOW="${ESC}[33m" MAGENTA="${ESC}[35m" CYAN="${ESC}[36m"
else
  B='' D='' R='' RED='' GREEN='' YELLOW='' MAGENTA='' CYAN=''
fi
if [ "$UTF8" = 1 ]; then
  S_OK='✔' S_WARN='⚠' S_FAIL='✖' S_DOT='•'
else
  S_OK='+' S_WARN='!' S_FAIL='x' S_DOT='-'
fi

# The log: every line shown, and the output of git, go to LOG_FILE
# (install.log). Until the directory is chosen the lines wait in LOG_BUFFER.
LOG_FILE=""
LOG_BUFFER=""
to_log() {
  line="$(date '+%H:%M:%S' 2>/dev/null) $*"
  if [ -n "$LOG_FILE" ]; then
    printf '%s\n' "$line" >>"$LOG_FILE" 2>/dev/null || true
  else
    LOG_BUFFER="$LOG_BUFFER$line
"
  fi
}

# Step numbers: this script's 3 steps, then up.sh's 9 (10 for a local build).
STEP=0
STEPS=12
emoji() { [ "$UTF8" = 1 ] && printf '%s ' "$1" || true; }
step() { # emoji message
  STEP=$((STEP + 1))
  to_log "== [$STEP/$STEPS] $2"
  if [ "$FANCY" = 1 ]; then
    printf '\n%s%s[%s/%s]%s %s%s%s\n' "$(emoji "$1")" "$D" "$STEP" "$STEPS" "$R" "$B$CYAN" "$2" "$R"
  else
    echo "[hegemony-demo] [$STEP/$STEPS] $2"
  fi
}
# A heading without a number (the plan).
heading() { # emoji message
  to_log "== $2"
  if [ "$FANCY" = 1 ]; then
    printf '\n%s%s%s%s\n' "$(emoji "$1")" "$B$CYAN" "$2" "$R"
  else
    echo "[hegemony-demo] $2"
  fi
}
log() {
  to_log "   $*"
  if [ "$FANCY" = 1 ]; then
    printf '   %s%s %s%s\n' "$D" "$S_DOT" "$*" "$R"
  else
    echo "[hegemony-demo] $*"
  fi
}
ok() {
  to_log "ok $*"
  if [ "$FANCY" = 1 ]; then
    printf '   %s%s%s %s\n' "$GREEN" "$S_OK" "$R" "$*"
  else
    echo "[hegemony-demo] $*"
  fi
}
warn() {
  to_log "WARNING $*"
  if [ "$FANCY" = 1 ]; then
    printf '   %s%s %s%s\n' "$YELLOW" "$S_WARN" "$*" "$R" >&2
  else
    echo "[hegemony-demo] WARNING: $*" >&2
  fi
}
err() {
  to_log "ERROR $*"
  if [ "$FANCY" = 1 ]; then
    printf '\n%s%s Error:%s %s\n' "$RED$B" "$S_FAIL" "$R" "$*" >&2
  else
    echo "[hegemony-demo] ERROR: $*" >&2
  fi
  if [ -n "$LOG_FILE" ]; then
    if [ "$FANCY" = 1 ]; then
      printf '   %sThe full log: %s%s\n' "$D" "$FINAL_LOG" "$R" >&2
    else
      echo "[hegemony-demo] The full log: $FINAL_LOG" >&2
    fi
  fi
  exit 1
}

# ------------------------------------------------------------------ the logo
# The hedgehog of the Hegemony logo in 256 colours, two pixels to a character
# (the upper and lower halves of "▀"). LOGO_ART holds one letter per pixel:
# "." is empty, any other letter the colour at that place in LOGO_PALETTE.
# deploy/compose/logo.py regenerates both from the brand image.
LOGO_PALETTE='17 18 19 24 25 26 31 32 33 37 38 39 44 45 50 51 53 54 55 56 60 61 62 63 68 69 74 75 81 98 99 105 111 134 135 141 147 177'
LOGO_ART='
...............N..................
...........FHH.HHV..i.............
.......GHFEHLLLHWZXdeV............
.......ENNLLLLLIWXXXXWRRR.........
.......HNNNNLKHHHXXXXWSSS.........
....HKNNNNNKKabcbWXXXXWSSRSS......
....HKKNPNKabbbbbWXXXWWSSSTV......
....KNNNPNcbbbbbbYWWWWddSSSSdi....
..GNNNPNMMbbbbbbbbWWdeedSSSSed....
NKNNNNKNNKbYbgkkfYWeddVVSVSSS.....
.HKKKKHLLHbbfjlljgWdeWKMEEEVR.....
..HLHEbLbLYbgl.lkgWdedKNNMPPK.....
.EIIFWLbbbYbgkllkgYdedHNNMPPPE....
.FIHWXYbbbbYbfjggccaWHNNNMKOOMD...
.CHFWZWHbbbYbZbbbcPMNNNNMKKOOOMG..
..YWXWWWWWYZYYbYYaMPNLNKHKKMOOOPMM
.VWWWWXXXWWWVWWWXYKNLNKHKKKKMMMJJ.
.hiddXWWXXXWWWXXXWLLLKFZYHHGGGD...
.jhVSeWWXWWWXXXXXFLLLFWVU.........
....SedeVVVVVVVWVHLLEBBB..........
....SeeVARRRQ....FLLEDESR.........
....ReW...RR.....BLL..EVR.........
.....VWR..RRR.....FLK..ERR........
......RR...........HNN............
'

LOGO_CHARS=ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789

# The art as terminal lines, one per pair of pixel rows.
logo_lines() {
  printf '%s\n' "$LOGO_ART" | awk -v pal="$LOGO_PALETTE" -v chars="$LOGO_CHARS" -v e="$ESC" '
    BEGIN { n = split(pal, colour, " ") }
    NF == 0 { next }
    { row[++rows] = $0 }
    END {
      for (r = 1; r <= rows; r += 2) {
        top = row[r]; bottom = (r + 1 <= rows) ? row[r + 1] : ""
        line = ""
        for (i = 1; i <= length(top); i++) {
          t = index(chars, substr(top, i, 1)); b = index(chars, substr(bottom, i, 1))
          if (!t && !b) line = line " "
          else if (t && !b) line = line e "[38;5;" colour[t] "m▀" e "[0m"
          else if (!t && b) line = line e "[38;5;" colour[b] "m▄" e "[0m"
          else line = line e "[38;5;" colour[t] ";48;5;" colour[b] "m▀" e "[0m"
        }
        print line
      }
    }'
}

# HEGEMONY in big block letters, five rows, one colour per letter shaded
# blue to violet to cyan. Letters are split at "|" (awk counts bytes, not
# characters, in some versions).
WORDMARK_1='██   ██|███████| ██████ |███████|███    ███| ██████ |███    ██|██    ██'
WORDMARK_2='██   ██|██     |██      |██     |████  ████|██    ██|████   ██| ██  ██ '
WORDMARK_3='███████|█████  |██   ███|█████  |██ ████ ██|██    ██|██ ██  ██|  ████  '
WORDMARK_4='██   ██|██     |██    ██|██     |██  ██  ██|██    ██|██  ██ ██|   ██   '
WORDMARK_5='██   ██|███████| ██████ |███████|██      ██| ██████ |██   ████|   ██   '
wordmark_row() { # letters shift
  printf '%s\n' "$1" | awk -v e="$ESC" -v shift="$2" '
    BEGIN { n = split("33 39 63 69 99 105 135 141 171 177 141 105 69 45 51 87", g, " ") }
    {
      k = split($0, letter, "|"); out = ""
      for (i = 1; i <= k; i++)
        out = out (i > 1 ? " " : "") e "[1;38;5;" g[((i - 1) * 2 + shift) % n + 1] "m" letter[i]
      print out e "[0m"
    }'
}
# The five rows, ".sh" after the last.
wordmark() { # shift
  for row in "$WORDMARK_1" "$WORDMARK_2" "$WORDMARK_3" "$WORDMARK_4"; do
    printf '  %s\033[K\n' "$(wordmark_row "$row" "$1")"
  done
  printf '  %s %s%s.sh%s\033[K\n' "$(wordmark_row "$WORDMARK_5" "$1")" "$B" "$CYAN" "$R"
}

# Animate only on a terminal that sleeps in fractions of a second, and not
# in CI or when asked not to.
can_animate() {
  [ "${HEGEMONY_NO_ANIMATION:-0}" != 1 ] && [ -z "${CI:-}" ] && sleep 0.01 2>/dev/null
}

terminal_columns() {
  columns=$(stty size </dev/tty 2>/dev/null | awk '{ print $2 }')
  case "$columns" in '' | *[!0-9]*) columns=${COLUMNS:-80} ;; esac
  echo "$columns"
}

header() {
  if [ "$FANCY" != 1 ]; then
    log "Hegemony demo installer $INSTALLER_VERSION"
    return 0
  fi
  if [ "$UTF8" != 1 ] || [ "$(terminal_columns)" -lt 80 ]; then
    printf '\n  %s%sHegemony%s demo installer %s%s%s\n' "$(emoji 🦔)" "$B$MAGENTA" "$R" "$D" "$INSTALLER_VERSION" "$R"
    printf '  %sThe network automation platform, with a small lab, on your machine.%s\n' "$D" "$R"
    return 0
  fi
  animate=0
  ! can_animate || animate=1
  # The brand's stacked logo: the hedgehog grows in line by line above the
  # name, then a shimmer runs through the letters and settles.
  echo
  logo_lines | while IFS= read -r line; do
    printf '                    %s\n' "$line"
    [ "$animate" = 0 ] || sleep 0.03
  done
  echo
  wordmark 0
  if [ "$animate" = 1 ]; then
    shift=1
    while [ "$shift" -le 16 ]; do
      printf '%s[5A' "$ESC"
      wordmark "$shift"
      shift=$((shift + 1))
      sleep 0.05
    done
    printf '%s[5A' "$ESC"
    wordmark 0
  fi
  printf '\n  %sDemo installer%s %s%s%s  %s·  Network automation, with a small lab, on your machine.%s\n' \
    "$B" "$R" "$D" "$INSTALLER_VERSION" "$R" "$D" "$R"
}

usage() {
  cat <<'EOF'
Hegemony demo installer.

Usage: install.sh [options]
  --dir <dir>     install into exactly this directory (env HEGEMONY_DEMO_DIR).
                  Without it the installer asks, suggesting ./hegemony-demo;
                  a folder typed there gets a hegemony-demo folder inside it.
                  Off a terminal it uses ./hegemony-demo.
  --ref <ref>     demo tag or branch (env HEGEMONY_DEMO_REF; default: this installer's
                  release, or main)
  --preflight     check this machine and stop
  --no-up         clone and configure, do not start the stack
  -y, --yes       do not ask before installing (env HEGEMONY_ASSUME_YES=1);
                  off a terminal it never asks
  --host-address <address>
                  let devices outside this machine fetch download links (env
                  HEGEMONY_DEMO_HOST_ADDRESS; "off" turns it off again). See below.
  --version       print the installer version
  --help          print this help

Requires:
  System   x86-64 only: Linux, an Intel Mac with Docker Desktop, or Windows
           through WSL 2 with Docker Desktop's WSL integration on for the
           distribution. ARM64 hosts and Apple Silicon Macs are not supported.
  Docker   Docker Engine or Docker Desktop with Compose 2.24 or newer.
  Memory   6 GiB for Docker at least, 8 GiB recommended.
  Disk     15 GiB free for Docker at least, 25 GiB recommended.
  Tools    git, curl, bash.
  Ports    8080 8081 8025 9000 3000 8182 free on 127.0.0.1.
--preflight checks all of it. Requirements and supported versions:
https://hegemony.sh/docs/getting-started

Environment (all optional):
  HEGEMONY_DEMO_PASSWORD      the demo users' password (12+ letters, digits, ._~+-);
                              default: generated, and kept in
                              deploy/compose/.local/demo.env
  HEGEMONY_PLATFORM_VERSION   run this platform release instead of the pinned one
  HEGEMONY_SKIP_RESOURCE_CHECKS=1   skip the memory and disk checks
  NO_COLOR=1 or HEGEMONY_PLAIN=1    plain output, no colours or emojis (off a
                                    terminal it is always plain)

Devices outside this machine (a real router or server on your network):
  HEGEMONY_DEMO_HOST_ADDRESS  this machine's address as those devices reach it
                              (an IPv4 address or a DNS name). The download
                              links steps hand a device then point at
                              http://<address>:8080/api, and the web UI port
                              8080 is published on every interface, not just
                              127.0.0.1, so the login page is reachable from
                              your network too: use it on a trusted network
                              only. Kept for later runs; "off" turns it off.

Before launch only (private repositories and images), never needed after:
  HEGEMONY_GIT_TOKEN          token to clone private repositories from github.com
  HEGEMONY_GHCR_TOKEN         read:packages token for ghcr.io (HEGEMONY_GHCR_USER optional)
Tokens are read from the environment only and never printed. The ghcr.io
token sits in a temporary Docker configuration while the images are pulled,
deleted when the run ends; a killed run can leave it behind.
EOF
}

# ------------------------------------------------------------------ preflight

need() { # command, what for
  command -v "$1" >/dev/null 2>&1 || err "$1 is required ($2)"
}

# Inside WSL. HEGEMONY_WSL=1 or 0 overrides the detection (the tests use it).
in_wsl() {
  case "${HEGEMONY_WSL:-}" in
    1) return 0 ;;
    0) return 1 ;;
  esac
  [ -n "${WSL_DISTRO_NAME:-}" ] && return 0
  [ -e /proc/sys/fs/binfmt_misc/WSLInterop ] && return 0
  grep -qi microsoft /proc/version 2>/dev/null
}

# Inside WSL without Docker Desktop's WSL integration, `docker` is found
# through Windows interop: Docker Desktop's Windows client (a shim under
# /mnt/c/... that runs docker.exe). It runs, but a Windows process gets only
# the variables WSLENV lists and sees Linux paths as \\wsl.localhost\...,
# so Compose later misses the settings compose.sh exports. Refuse it here.
# HEGEMONY_WSL_MOUNT_ROOT is where Windows drives are mounted (default /mnt).
check_wsl_docker() {
  in_wsl || return 0
  docker_path=$(command -v docker)
  resolved=$(readlink -f "$docker_path" 2>/dev/null) || resolved=$docker_path
  windows=""
  for path in "$docker_path" "$resolved"; do
    case "$path" in
      "${HEGEMONY_WSL_MOUNT_ROOT:-/mnt}"/[A-Za-z]/* | *.exe | *.EXE) windows=1 ;;
    esac
  done
  # The client's own answer covers a drive mounted elsewhere; it does not
  # need the daemon, though `docker version` exits non-zero without one.
  client_os=$(docker version --format '{{.Client.Os}}' 2>/dev/null || true)
  [ "$client_os" != windows ] || windows=1
  [ -n "$windows" ] || return 0
  distribution=${WSL_DISTRO_NAME:-this distribution}
  err "docker here is Docker Desktop's Windows client ($docker_path), not a Linux one,
       because Docker Desktop's WSL integration is off for $distribution. Compose would
       not get the demo's settings. To fix it:
       1. Docker Desktop > Settings > Resources > WSL integration: turn on $distribution,
          then Apply & restart.
       2. In Windows PowerShell, run: wsl --shutdown
       3. Reopen $distribution and check that 'command -v docker' prints a Linux path
          such as /usr/bin/docker, then run the installer again."
}

check_tools() {
  need git "to clone the demo and the platform"
  need curl "to download plugin wheels"
  need bash "the demo's helper scripts are bash"
  need docker "https://docs.docker.com/engine/install/"
  check_wsl_docker
  ok "git, curl and bash found"
  docker info >/dev/null 2>&1 \
    || err "cannot talk to the Docker daemon: is it running, and may your user use it?
       (Linux: add yourself to the docker group, then log in again)"
  compose_version=$(docker compose version --short 2>/dev/null) \
    || err "the Docker Compose v2 plugin ('docker compose') is required"
  compose_version=${compose_version#v}
  compose_major=${compose_version%%.*}
  compose_rest=${compose_version#*.}
  compose_minor=${compose_rest%%.*}
  case "$compose_major$compose_minor" in *[!0-9]* | '') err "cannot read the Compose version: $compose_version" ;; esac
  if [ "$compose_major" -lt 2 ] || { [ "$compose_major" -eq 2 ] && [ "$compose_minor" -lt 24 ]; }; then
    err "Docker Compose 2.24 or newer is required (found $compose_version)"
  fi
  ok "Docker is running, with Compose $compose_version"
}

check_platform() {
  case "$(uname -s)" in
    Linux | Darwin) ;;
    *) err "unsupported system $(uname -s): use Linux or macOS (on Windows, run it inside WSL 2)" ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) ;;
    *) err "unsupported CPU architecture $(uname -m): the images are built for x86-64 only" ;;
  esac
  os=$(uname -s)
  [ "$os" != Darwin ] || os=macOS
  ok "$os on $(uname -m)"
}

# Memory and disk as Docker sees them: on macOS that is the Docker Desktop VM.
check_resources() {
  if [ "${HEGEMONY_SKIP_RESOURCE_CHECKS:-0}" = 1 ]; then
    warn "skipping the memory and disk checks (HEGEMONY_SKIP_RESOURCE_CHECKS=1)"
    return 0
  fi
  memory=$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)
  case "$memory" in *[!0-9]* | '') memory=0 ;; esac
  memory_gib=$((memory / 1073741824))
  if [ "$memory" -gt 0 ]; then
    [ "$memory_gib" -ge "$MIN_MEMORY_GIB" ] \
      || err "Docker has ${memory_gib} GiB of memory; the demo needs at least ${MIN_MEMORY_GIB} GiB
       (${WANT_MEMORY_GIB} recommended). Docker Desktop: Settings > Resources."
    [ "$memory_gib" -ge "$WANT_MEMORY_GIB" ] \
      || warn "Docker has ${memory_gib} GiB of memory; ${WANT_MEMORY_GIB} GiB is recommended"
    [ "$memory_gib" -lt "$WANT_MEMORY_GIB" ] || ok "${memory_gib} GiB of memory for Docker"
  fi
  docker_root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
  # On macOS the root is inside the VM; measure the install directory instead.
  [ -n "$docker_root" ] && [ -d "$docker_root" ] || docker_root=$1
  free_kib=$(df -Pk "$docker_root" 2>/dev/null | awk 'NR == 2 { print $4 }')
  case "$free_kib" in *[!0-9]* | '') return 0 ;; esac
  free_gib=$((free_kib / 1048576))
  [ "$free_gib" -ge "$MIN_DISK_GIB" ] \
    || err "only ${free_gib} GiB free for Docker at $docker_root; the demo needs ${MIN_DISK_GIB} GiB
       (${WANT_DISK_GIB} recommended)"
  [ "$free_gib" -ge "$WANT_DISK_GIB" ] \
    || warn "${free_gib} GiB free for Docker at $docker_root; ${WANT_DISK_GIB} GiB is recommended"
  [ "$free_gib" -lt "$WANT_DISK_GIB" ] || ok "${free_gib} GiB of free disk for Docker"
}

port_in_use() { # port
  if command -v ss >/dev/null 2>&1; then
    ss -Hltn "sport = :$1" 2>/dev/null | grep -q .
  elif command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
  else
    return 1
  fi
}

# A port the demo's own running stack holds is fine (a re-run).
check_ports() {
  for port in $PORTS; do
    port_in_use "$port" || continue
    ours=$(for project in hegemony-demo hegemony-lab; do
      docker ps -q --filter "label=com.docker.compose.project=$project" \
        --filter "publish=$port" 2>/dev/null || true
    done)
    [ -n "$ours" ] && continue
    err "port $port is in use by another program; the demo publishes 8080 (UI), 8081
       (login), 8025 (mail), 9000 (object store), 3000 (Git) and 8182 (lab console) on 127.0.0.1. Stop that program and re-run."
  done
  ok "ports $(echo "$PORTS" | sed 's/ /, /g') are free"
}

# ---------------------------------------------------------------- git access

# A token for private repositories, handed to git through its environment
# (GIT_CONFIG_*), so it shows on no command line and lands in no file.
use_git_token() {
  [ -n "${HEGEMONY_GIT_TOKEN:-}" ] || return 0
  basic=$(printf 'x-access-token:%s' "$HEGEMONY_GIT_TOKEN" | base64 | tr -d '\n')
  GIT_CONFIG_COUNT=1
  GIT_CONFIG_KEY_0=http.https://github.com/.extraheader
  GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $basic"
  export GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0
  unset basic
}

clone_or_update() { # url ref dest
  if [ -d "$3/.git" ]; then
    log "Updating $(basename "$3") to $2"
    git -C "$3" fetch -q --depth 1 origin "$2" 2>>"${LOG_FILE:-/dev/null}" \
      || err "cannot fetch $2 from $1 (check the ref and your network)"
    git -C "$3" checkout -q --detach FETCH_HEAD
    ok "$(basename "$3") at $2"
  else
    log "Cloning $(basename "$3") at $2"
    git -c advice.detachedHead=false clone -q --depth 1 --branch "$2" "$1" "$3" 2>>"${LOG_FILE:-/dev/null}" \
      || err "cannot clone $2 from $1 (check the ref and your network; a private
       repository needs HEGEMONY_GIT_TOKEN before launch)"
    ok "$(basename "$3") at $2"
  fi
}

# The checkout this script runs from, when it is run as a file inside one.
own_checkout() {
  case "$0" in
    */install.sh | install.sh) ;;
    *) return 1 ;;
  esac
  dir=$(cd -- "$(dirname -- "$0")" 2>/dev/null && pwd) || return 1
  [ -f "$dir/spec/basic.yaml" ] && [ -f "$dir/platform.env" ] || return 1
  echo "$dir"
}

pinned() { # key file
  sed -n "s/^$1=//p" "$2" | tail -n 1 | tr -d '"'
}

# ------------------------------------------------------------------ settings

random_hex() {
  # 64 hex digits (32 bytes) from the kernel's random source.
  LC_ALL=C tr -dc '0-9a-f' </dev/urandom 2>/dev/null | head -c 64 || true
}

random_password() {
  # 24 characters from the kernel's random source; no shell or JSON specials.
  LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom 2>/dev/null | head -c 24 || true
}

# An IPv4 address or a DNS name, as devices on the network reach this
# machine. Not loopback or the unspecified address: only this machine reaches
# those.
valid_host_address() {
  [ -n "$1" ] && [ "${#1}" -le 253 ] || return 1
  case "$1" in *[!A-Za-z0-9.-]* | .* | *. | *..*) return 1 ;; esac
  lower=$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')
  case "$lower" in localhost | *.localhost) return 1 ;; esac
  case "$1" in
    *[!0-9.]*)
      # A DNS name: labels of 1 to 63 letters, digits and hyphens, neither
      # starting nor ending with a hyphen.
      old_ifs=$IFS
      IFS=.
      # shellcheck disable=SC2086 # split on the dots on purpose
      set -- $1
      IFS=$old_ifs
      for label in "$@"; do
        [ "${#label}" -le 63 ] || return 1
        case "$label" in -* | *-) return 1 ;; esac
      done
      ;;
    *)
      # An IPv4 address: four numbers from 0 to 255.
      old_ifs=$IFS
      IFS=.
      # shellcheck disable=SC2086 # split on the dots on purpose
      set -- $1
      IFS=$old_ifs
      [ "$#" -eq 4 ] || return 1
      for octet in "$@"; do
        [ "${#octet}" -le 3 ] && [ "$octet" -le 255 ] || return 1
      done
      [ "$1" -ne 127 ] && [ "$1" -ne 0 ] || return 1
      ;;
  esac
  return 0
}

valid_password() {
  [ "${#1}" -ge 12 ] && [ "${#1}" -le 128 ] || return 1
  case "$1" in *[!A-Za-z0-9._~+-]*) return 1 ;; esac
  return 0
}

# deploy/compose/.local/demo.env: the generated passwords and what this
# install chose. Created once; later runs keep the password.
write_local_env() { # demo_root platform_dir platform_version
  local_dir="$1/deploy/compose/.local"
  local_env="$local_dir/demo.env"
  (umask 077 && mkdir -p "$local_dir")
  password=""
  admin_password=""
  registry_key=""
  host_address=""
  if [ -f "$local_env" ]; then
    password=$(pinned HEGEMONY_DEMO_PASSWORD "$local_env")
    admin_password=$(pinned KEYCLOAK_ADMIN_PASSWORD "$local_env")
    registry_key=$(pinned HEGEMONY_REGISTRY_TOKEN_KEY "$local_env")
    host_address=$(pinned HEGEMONY_DEMO_HOST_ADDRESS "$local_env")
  fi
  # Kept from the last run unless given again; "off" removes it.
  case "${HEGEMONY_DEMO_HOST_ADDRESS:-}" in
    '') ;;
    off) host_address="" ;;
    *)
      valid_host_address "$HEGEMONY_DEMO_HOST_ADDRESS" \
        || err "HEGEMONY_DEMO_HOST_ADDRESS must be an IPv4 address or a DNS name that devices
       on your network reach this machine at (not localhost or 127.x), or off"
      host_address=$HEGEMONY_DEMO_HOST_ADDRESS
      ;;
  esac
  # The UI's port as Compose publishes it: the environment first, then the
  # demo's settings.
  ui_port=${UI_PORT:-$(pinned UI_PORT "$1/deploy/compose/.env.demo")}
  case "${ui_port:-8080}" in *[!0-9]*) err "UI_PORT must be a port number, not: $ui_port" ;; esac
  if [ -n "${HEGEMONY_DEMO_PASSWORD:-}" ]; then
    valid_password "$HEGEMONY_DEMO_PASSWORD" \
      || err "HEGEMONY_DEMO_PASSWORD must be 12 to 128 letters, digits or ._~+-"
    if [ -n "$password" ] && [ "$password" != "$HEGEMONY_DEMO_PASSWORD" ]; then
      warn "keeping the password the stack was first started with; to change it: task reset, then re-run"
    else
      password=$HEGEMONY_DEMO_PASSWORD
    fi
  fi
  [ -n "$password" ] || password=$(random_password)
  [ -n "$admin_password" ] || admin_password=$(random_password)
  [ -n "$registry_key" ] || registry_key=$(random_hex)
  [ "${#registry_key}" -eq 64 ] || err "could not generate the registry token key (no /dev/urandom?)"
  valid_password "$password" || err "could not generate a password (no /dev/urandom?)"
  (
    umask 077
    {
      echo "# Written by install.sh. DEMO ONLY: the demo users' and the Keycloak console's"
      echo "# passwords, generated on this machine. Keep this file to yourself."
      echo "HEGEMONY_DEMO_PASSWORD=$password"
      echo "KEYCLOAK_ADMIN_PASSWORD=$admin_password"
      echo "# Signs the bearer tokens of the platform's container registry."
      echo "HEGEMONY_REGISTRY_TOKEN_KEY=$registry_key"
      echo "HEGEMONY_PLATFORM_DIR=$2"
      [ -z "$3" ] || echo "HEGEMONY_PLATFORM_VERSION=$3"
      if [ -n "$host_address" ]; then
        # Devices outside this machine fetch download links through the web
        # UI's proxy, so its port listens on every interface.
        echo "HEGEMONY_DEMO_HOST_ADDRESS=$host_address"
        echo "UI_BIND_ADDRESS=0.0.0.0"
        echo "HEGEMONY_API_EXTERNAL_URL=http://$host_address:${ui_port:-8080}/api"
      fi
      # The platform build of the running stack (up.sh records it; a bring-up
      # sets it again).
      [ ! -f "$local_env" ] \
        || sed -n '/^HEGEMONY_PLATFORM_BUILD=/p; /^HEGEMONY_PLATFORM_BUILD_DIR=/p' "$local_env"
    } >"$local_env.new"
    mv -f "$local_env.new" "$local_env"
  )
  chmod 600 "$local_env"
  unset password admin_password registry_key
  configured_host_address=$host_address
}

# ---------------------------------------------------------------- the plan

# What a run is about to do, shown before anything is downloaded or written.
# Measured with release 1.0.0: disk from `docker images`, containers from
# the stack (lab and platform), time with the lab images already built.
IMAGES_GB=6
CONTAINERS=31
FIRST_RUN_MINUTES=5

plan_row() { # label value [note]
  to_log "   ${1:+$1: }$2${3:+ ($3)}"
  if [ "$FANCY" = 1 ]; then
    printf '   %s%-12s%s %s' "$D" "$1" "$R" "$2"
    [ -z "${3:-}" ] || printf '  %s%s%s' "$D" "$3" "$R"
    printf '\n'
  else
    echo "[hegemony-demo]   ${1:+$1: }$2${3:+ ($3)}"
  fi
}

# The platform release a demo ref pins, read without cloning: the checkout
# this runs from, or platform.env on GitHub. Empty when it cannot be read.
planned_platform_version() {
  if [ -n "${HEGEMONY_PLATFORM_VERSION:-}" ]; then
    echo "$HEGEMONY_PLATFORM_VERSION"
  elif [ -n "$own" ] && checkout=$(own_checkout); then
    pinned HEGEMONY_PLATFORM_VERSION "$checkout/platform.env"
  elif [ "$DEMO_REPO" = https://github.com/hegemony-sh/hegemony-demo.git ]; then
    curl -fsSL --max-time 5 \
      "https://raw.githubusercontent.com/hegemony-sh/hegemony-demo/$DEMO_REF/platform.env" 2>/dev/null \
      | sed -n 's/^HEGEMONY_PLATFORM_VERSION=//p' | tail -n 1 | tr -d '"'
  fi
}

# The host address this run will use, as write_local_env decides it: the one
# given now ("off" for none), else the one an earlier install kept.
planned_host_address() { # install_dir
  case "${HEGEMONY_DEMO_HOST_ADDRESS:-}" in
    off) return 0 ;;
    ?*) echo "$HEGEMONY_DEMO_HOST_ADDRESS"; return 0 ;;
  esac
  if [ -n "$own" ]; then
    kept="$(own_checkout)/deploy/compose/.local/demo.env"
  else
    kept="$1/demo/deploy/compose/.local/demo.env"
  fi
  [ ! -f "$kept" ] || pinned HEGEMONY_DEMO_HOST_ADDRESS "$kept"
}

show_plan() { # install_dir
  heading 📋 "The plan"
  if [ -n "$own" ] && checkout=$(own_checkout); then
    plan_row "Directory" "$checkout" "this checkout, used as it is"
  elif [ -f "$1/demo/deploy/compose/.local/demo.env" ]; then
    plan_row "Directory" "$1" "already installed: update it, keep its data and password"
  elif [ ! -e "$1" ]; then
    plan_row "Directory" "$1" "new folder"
  elif [ -z "$(ls -A "$1" 2>/dev/null)" ]; then
    plan_row "Directory" "$1" "empty"
  else
    plan_row "Directory" "$1" "exists; adds demo/, platform/ and install.log, leaves the rest"
  fi
  plan_row "Demo" "hegemony-demo $DEMO_REF"
  # Where the platform checkout goes, as main decides it.
  if [ -n "${HEGEMONY_PLATFORM_DIR:-}" ]; then
    plan_row "Platform at" "$HEGEMONY_PLATFORM_DIR" "your checkout, used as it is"
  elif [ -n "$own" ]; then
    plan_row "Platform at" "$(cd -- "$(own_checkout)/.." && pwd)/hegemony" "beside this checkout"
  else
    plan_row "Platform at" "$1/platform"
  fi
  platform=$(planned_platform_version)
  case "$platform" in
    '' | placeholder-*) plan_row "Platform" "the release the demo pins" ;;
    *) plan_row "Platform" "Hegemony $platform" ;;
  esac
  if [ -n "$no_up" ]; then
    plan_row "Then" "stop: the stack is not started (--no-up)"
  else
    plan_row "Images" "about $IMAGES_GB GB of disk for container images" "downloaded once; later runs reuse them"
    plan_row "Runs" "$CONTAINERS containers: the platform and a lab of routers and servers" "a few only run setup, then exit"
    host_address=$(planned_host_address "$1")
    if [ -n "$host_address" ]; then
      plan_row "Ports" "$(echo "$PORTS" | sed 's/ /, /g')" "on 127.0.0.1, except:"
      plan_row "" "8080 (web UI) on every interface" "devices use http://$host_address:8080; trusted network only"
    else
      plan_row "Ports" "$(echo "$PORTS" | sed 's/ /, /g')" "on 127.0.0.1 only"
    fi
    plan_row "Takes" "about $FIRST_RUN_MINUTES minutes the first time" "longer on a slow connection"
  fi
  plan_row "Writes" "only in the folders above and in Docker" "nothing system-wide, no sudo"
  if [ -n "$own" ]; then
    plan_row "Log" "deploy/compose/.local/install.log" "every step and command output"
  else
    plan_row "Log" "$1/install.log" "every step and command output"
  fi
}

# Whether to ask: on a terminal, unless told yes. `curl ... | sh` reads the
# script from stdin, so answers come from /dev/tty.
can_ask() {
  [ "${HEGEMONY_ASSUME_YES:-0}" != 1 ] && [ -t 1 ] && (: </dev/tty) 2>/dev/null
}

# The install directory: always a folder named hegemony-demo, by default in
# the current directory. On a terminal the person can type another parent
# folder (created if missing); the demo then goes into hegemony-demo inside
# it, unless the path they type already ends in hegemony-demo. Run inside an
# install, that install is the default.
choose_dir() {
  here=$(pwd)
  if [ -f "$here/.hegemony-demo" ]; then
    default=$here
  else
    default="$here/hegemony-demo"
  fi
  install_dir=$default
  if can_ask; then
    shown=./hegemony-demo
    [ "$default" != "$here" ] || shown=.
    if [ "$FANCY" = 1 ]; then
      printf '\n%s%sWhere should the demo go?%s\n' "$(emoji 📁)" "$B" "$R"
      printf '   Enter installs into %s%s%s   %s(%s)%s\n' "$B$CYAN" "$shown" "$R" "$D" "$default" "$R"
      printf '   %sOr type a folder; the demo goes into a new hegemony-demo folder inside it:%s ' "$D" "$R"
    else
      printf '[hegemony-demo] Install into %s (%s). Enter keeps it, or type a folder\n' "$shown" "$default"
      printf '[hegemony-demo] (the demo goes into hegemony-demo inside it): '
    fi
    answer=""
    read -r answer </dev/tty || answer=""
    if [ -n "$answer" ]; then
      # A literal ~ the person typed, expanded here.
      # shellcheck disable=SC2088
      case "$answer" in
        "~") answer=$HOME ;;
        "~/"*) answer="$HOME/${answer#"~/"}" ;;
      esac
      case "$answer" in /*) ;; *) answer="$here/$answer" ;; esac
      answer=$(printf '%s' "$answer" | sed 's://*:/:g; s:/\./:/:g; s:/$::')
      case "$answer" in
        */hegemony-demo) install_dir=$answer ;;
        *) install_dir="$answer/hegemony-demo" ;;
      esac
      if [ "$FANCY" = 1 ]; then
        printf '   %s→%s %s%s%s\n' "$CYAN" "$R" "$B" "$install_dir" "$R"
      else
        log "Installing into $install_dir"
      fi
    fi
  fi
  [ ! -e "$install_dir" ] || [ -d "$install_dir" ] || err "$install_dir exists and is not a directory"
  to_log "install directory: $install_dir"
}

# Ask before doing anything, on a terminal. `curl ... | sh` reads the script
# from stdin, so the answer comes from /dev/tty. Off a terminal, with --yes
# or HEGEMONY_ASSUME_YES=1, go ahead without asking.
confirm() {
  can_ask || return 0
  if [ "$FANCY" = 1 ]; then
    printf '\n%s%sGo ahead?%s %s[Y/n]%s ' "$(emoji ❓)" "$B" "$R" "$D" "$R"
  else
    printf '[hegemony-demo] Go ahead? [Y/n] '
  fi
  answer=""
  read -r answer </dev/tty || answer=n
  case "$answer" in
    '' | [Yy] | [Yy][Ee][Ss]) return 0 ;;
  esac
  if [ "$FANCY" = 1 ]; then
    printf '\n   %sStopped. Nothing was downloaded or changed.%s\n\n' "$D" "$R"
  else
    log "Stopped. Nothing was downloaded or changed."
  fi
  exit 0
}

# ---------------------------------------------------------------------- main

main() {
  install_dir=${HEGEMONY_DEMO_DIR:-}
  preflight_only=""
  no_up=""
  ref_given=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --dir) install_dir=${2:?--dir needs a value}; shift 2 ;;
      --ref) DEMO_REF=${2:?--ref needs a value}; ref_given=1; shift 2 ;;
      --preflight) preflight_only=1; shift ;;
      --no-up) no_up=1; shift ;;
      -y | --yes) HEGEMONY_ASSUME_YES=1; shift ;;
      --host-address)
        HEGEMONY_DEMO_HOST_ADDRESS=${2:?--host-address needs a value}
        export HEGEMONY_DEMO_HOST_ADDRESS
        shift 2
        ;;
      --version) echo "$INSTALLER_VERSION"; exit 0 ;;
      -h | --help) usage; exit 0 ;;
      *) err "unknown option: $1 (see --help)" ;;
    esac
  done
  [ -z "${HEGEMONY_DEMO_REF:-}" ] || ref_given=1
  [ "${HEGEMONY_PLATFORM_BUILD:-release}" != local ] || STEPS=13
  [ -z "$no_up" ] || STEPS=3
  FINAL_LOG=""
  to_log "Hegemony demo installer $INSTALLER_VERSION"

  header
  step 🔍 "Checking this machine ..."
  check_platform
  check_tools
  check_resources "$(pwd)"
  check_ports
  own=""
  # Run from a checkout, the installer uses it, unless --ref or --dir asks
  # for a fresh install elsewhere.
  [ -n "$ref_given" ] || [ -n "$install_dir" ] || ! own_checkout >/dev/null || own=1
  if [ -n "$install_dir" ]; then
    case "$install_dir" in /*) ;; *) install_dir="$(pwd)/$install_dir" ;; esac
  elif [ -n "$own" ]; then
    install_dir=$(pwd)
  elif [ -n "$preflight_only" ]; then
    install_dir="$(pwd)/hegemony-demo"
  else
    choose_dir
  fi
  show_plan "$install_dir"
  if [ -n "$preflight_only" ]; then
    if [ "$FANCY" = 1 ]; then
      printf '\n%s%sPreflight checks passed.%s This machine can run the demo.\n' "$(emoji ✅)" "$B$GREEN" "$R"
    else
      log "Preflight checks passed."
    fi
    exit 0
  fi
  confirm
  created=0
  [ -n "$own" ] || [ -d "$install_dir" ] || created=1
  mkdir -p "$install_dir" || err "cannot create $install_dir"
  install_dir=$(cd -- "$install_dir" && pwd)
  # The log moves next to the demo: install.log in the install directory,
  # or in the checkout's local settings when run from a checkout.
  if [ -n "$own" ]; then
    FINAL_LOG="$(own_checkout)/deploy/compose/.local/install.log"
    (umask 077 && mkdir -p "$(dirname -- "$FINAL_LOG")")
  else
    FINAL_LOG="$install_dir/install.log"
    # Marks what install.sh made, for ./demo uninstall; created=1 lets it
    # remove the directory too, once empty.
    [ -f "$install_dir/.hegemony-demo" ] || echo "created=$created" >"$install_dir/.hegemony-demo"
  fi
  printf '%s' "$LOG_BUFFER" >>"$FINAL_LOG"
  LOG_BUFFER=""
  LOG_FILE=$FINAL_LOG

  step 📥 "Getting the demo and the platform ..."
  use_git_token
  # Run from inside a checkout (sh install.sh), the installer uses that
  # checkout as it is; piped from curl, it clones the demo at its ref.
  if [ -n "$own" ] && demo_root=$(own_checkout); then
    ok "Using the checkout at $demo_root"
    default_platform_dir="$demo_root/../hegemony"
  else
    demo_root="$install_dir/demo"
    # Mark a checkout this installer cloned, so ./demo uninstall deletes it;
    # one that was already there (someone's own clone) stays unmarked.
    demo_was_there=""
    [ ! -d "$demo_root/.git" ] || demo_was_there=1
    clone_or_update "$DEMO_REPO" "$DEMO_REF" "$demo_root"
    [ -n "$demo_was_there" ] || : >"$demo_root/.hegemony-demo-clone"
    default_platform_dir="$install_dir/platform"
  fi

  version=$(pinned HEGEMONY_PLATFORM_VERSION "$demo_root/platform.env")
  override=${HEGEMONY_PLATFORM_VERSION:-}
  [ -z "$override" ] || version=$override
  case "$version" in
    '') err "no HEGEMONY_PLATFORM_VERSION in $demo_root/platform.env" ;;
    placeholder-*)
      err "this demo version pins no platform release yet ($version).
       Set HEGEMONY_PLATFORM_VERSION to the release to run, e.g. HEGEMONY_PLATFORM_VERSION=X.Y.Z"
      ;;
  esac
  case "$version" in
    *[!0-9A-Za-z.+-]*) err "not a version: $version" ;;
  esac

  # The platform checkout gives the Compose files. One the installer did not
  # create is never moved to another ref: point HEGEMONY_PLATFORM_DIR at it.
  platform_dir=${HEGEMONY_PLATFORM_DIR:-$default_platform_dir}
  platform_repo=$(pinned HEGEMONY_PLATFORM_REPO "$demo_root/platform.env")
  if [ -n "${HEGEMONY_PLATFORM_DIR:-}" ]; then
    [ -d "$platform_dir/deploy/compose" ] || err "HEGEMONY_PLATFORM_DIR=$platform_dir has no deploy/compose"
    ok "Using the platform checkout at $platform_dir as it is"
  elif [ -d "$platform_dir" ] && [ ! -f "$platform_dir/.hegemony-demo-clone" ]; then
    err "$platform_dir exists and was not created by this installer. Set
       HEGEMONY_PLATFORM_DIR to use it as it is, or remove it."
  else
    clone_or_update "$platform_repo" "v$version" "$platform_dir"
    : >"$platform_dir/.hegemony-demo-clone"
  fi
  platform_dir=$(cd -- "$platform_dir" && pwd)

  step 🔐 "Configuring ..."
  write_local_env "$demo_root" "$platform_dir" "$override"
  ok "Demo password ready (kept in deploy/compose/.local/demo.env)"
  if [ -n "$configured_host_address" ]; then
    warn "devices on your network fetch download links from http://$configured_host_address:${ui_port:-8080}/api;
       the web UI and its login page listen on every interface. Use a trusted network.
       To turn it off: re-run with --host-address off"
  fi
  ok "Installed in $demo_root (platform $version)"

  if [ -n "$no_up" ]; then
    log "Not starting the stack (--no-up). Start it with:"
    log "  ${B}cd $demo_root && ./demo up${R}"
    exit 0
  fi
  # up.sh numbers its steps on from this script's, into the same log.
  step_file=$(mktemp)
  echo "$STEP" >"$step_file"
  HEGEMONY_UI_STEP_FILE=$step_file HEGEMONY_UI_STEPS=$STEPS HEGEMONY_DEMO_LOG=$LOG_FILE \
    HEGEMONY_DEMO_SHOW_PASSWORD=1 "$demo_root/deploy/compose/up.sh" || {
    rm -f "$step_file"
    # up.sh said what went wrong; point at everything.
    if [ "$FANCY" = 1 ]; then
      printf '   %sThe full log: %s%s\n\n' "$D" "$LOG_FILE" "$R" >&2
    else
      echo "[hegemony-demo] The full log: $LOG_FILE" >&2
    fi
    exit 1
  }
  rm -f "$step_file"
}

main "$@"
