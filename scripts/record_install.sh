#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later

# Record the demo installation as a terminal recording (asciicast v2), the way
# a user runs it: `curl -fsSL <url> | sh` from the current directory, with its
# two questions answered as a person would (Enter for ./hegemony-demo, y to go
# ahead; scripts/answer_installer.py types them). The E2E workflow records the
# published installer with it; hegemony.sh plays it on its home page.
#
#   scripts/record_install.sh [--url <installer url>] [--show-url <url>] <out.cast>
#
# --show-url is the address the typed command shows, when it differs from the
# one fetched: the E2E workflow fetches the release's own install.sh, which
# hegemony.sh/install.sh serves once the site picks up the release, and shows
# the hegemony.sh address a person types.
#
# It exits with the installer's status, so a failed install never passes as a
# good recording. Needs asciinema 2.x (`pipx install asciinema==2.4.0`).
# RECORD_TYPING_DELAY (seconds per typed character, default 0.04) and
# RECORD_PAUSE (seconds around the command and before each answer, default 1)
# set the pace; RECORD_ASK_TIMEOUT is how long to wait for a question.
set -euo pipefail

url=https://hegemony.sh/install.sh
show_url=
out=
while [ $# -gt 0 ]; do
  case "$1" in
    --url) url=${2:?--url needs a value}; shift 2 ;;
    --show-url) show_url=${2:?--show-url needs a value}; shift 2 ;;
    -h | --help) sed -n '7,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "record_install.sh: unknown option $1" >&2; exit 2 ;;
    *) out=$1; shift ;;
  esac
done
[ -n "$out" ] || { echo "usage: record_install.sh [--url <installer url>] [--show-url <url>] <out.cast>" >&2; exit 2; }
command -v asciinema >/dev/null || { echo "record_install.sh: asciinema is missing (pipx install asciinema==2.4.0)" >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# What runs inside the recording: a prompt, the typed command, the install.
# The installer's exit status leaves through a file: asciinema exits 0 anyway.
cat >"$work/session.sh" <<'EOF'
#!/usr/bin/env bash
set -o pipefail
cmd="curl -fsSL $RECORD_SHOW_URL | sh"
printf '\033[1;32m$\033[0m '
sleep "$RECORD_PAUSE"
for ((i = 0; i < ${#cmd}; i++)); do
  printf '%s' "${cmd:i:1}"
  sleep "$RECORD_TYPING_DELAY"
done
sleep "$RECORD_PAUSE"
printf '\n'
python3 -I "$RECORD_ANSWER" "$RECORD_URL"
status=$?
echo "$status" >"$RECORD_STATUS"
sleep "$RECORD_PAUSE"
EOF
chmod +x "$work/session.sh"

echo 1 >"$work/status"
RECORD_URL=$url RECORD_SHOW_URL=${show_url:-$url} RECORD_STATUS=$work/status RECORD_ANSWER=$(cd "$(dirname "$0")" && pwd)/answer_installer.py \
  RECORD_TYPING_DELAY=${RECORD_TYPING_DELAY:-0.04} RECORD_PAUSE=${RECORD_PAUSE:-1} \
  TERM=xterm-256color \
  asciinema rec --quiet --overwrite --cols 110 --rows 32 --idle-time-limit 2 \
  --title "Hegemony demo installation" --command "$work/session.sh" "$out"

status=$(cat "$work/status")
if [ "$status" != 0 ]; then
  echo "record_install.sh: the install failed (exit $status); the recording shows the failure: $out" >&2
fi
exit "$status"
