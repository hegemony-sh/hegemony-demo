#!/usr/bin/env bash
# shellcheck shell=bash
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Terminal output shared by the demo's bash scripts (install.sh has its own
# POSIX copy, as it runs before the checkout exists). Source it after setting
# ui_tag (default hegemony-demo).
#
# When stdout and stderr are both terminals, the output gets colours and
# symbols (emojis too when the locale is UTF-8). Anywhere else (a pipe, a
# log file, CI, TERM=dumb, NO_COLOR set, HEGEMONY_PLAIN=1) every line is the
# plain "[tag] message", so logs stay greppable.

# The colours and symbols are for the scripts that source this file.
# shellcheck disable=SC2034
ui_tag="${ui_tag:-hegemony-demo}"
ui_fancy=0
ui_utf8=0
if [[ -t 1 && -t 2 && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != dumb && "${HEGEMONY_PLAIN:-0}" != 1 ]]; then
  ui_fancy=1
  case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
    *[Uu][Tt][Ff]-8* | *[Uu][Tt][Ff]8*) ui_utf8=1 ;;
  esac
fi
if ((ui_fancy)); then
  ui_b=$'\033[1m' ui_d=$'\033[2m' ui_r=$'\033[0m'
  ui_red=$'\033[31m' ui_green=$'\033[32m' ui_yellow=$'\033[33m'
  ui_magenta=$'\033[35m' ui_cyan=$'\033[36m'
else
  ui_b='' ui_d='' ui_r='' ui_red='' ui_green='' ui_yellow='' ui_magenta='' ui_cyan=''
fi
if ((ui_utf8)); then
  ui_s_ok='✔' ui_s_warn='⚠' ui_s_fail='✖' ui_s_dot='•'
else
  ui_s_ok='+' ui_s_warn='!' ui_s_fail='x' ui_s_dot='-'
fi

# The log: every line shown, and the output of the long commands that
# ui_run hides, go to HEGEMONY_DEMO_LOG (install.sh points it at its
# install.log; up.sh defaults it to .local/up.log). Empty: no log.
ui_log() { [[ -z "${HEGEMONY_DEMO_LOG:-}" ]] || printf '%s %s\n' "$(date '+%H:%M:%S')" "$*" >>"$HEGEMONY_DEMO_LOG"; }

# Step numbers: "[4/12]" before each step while HEGEMONY_UI_STEPS (the total)
# and HEGEMONY_UI_STEP_FILE (the last number shown, shared with the scripts
# this one calls) are set. install.sh and up.sh set them; a script run on
# its own shows no numbers.
ui_step_number() {
  [[ -n "${HEGEMONY_UI_STEPS:-}" && -n "${HEGEMONY_UI_STEP_FILE:-}" ]] || return 0
  local n
  n=$(($(cat "$HEGEMONY_UI_STEP_FILE" 2>/dev/null || echo 0) + 1))
  echo "$n" >"$HEGEMONY_UI_STEP_FILE"
  printf '[%d/%d] ' "$n" "$HEGEMONY_UI_STEPS"
}

# The emoji, with a trailing space, on a UTF-8 terminal; else nothing.
ui_emoji() { ((ui_utf8)) && printf '%s ' "$1" || true; }

# A stage of the work: ui_step 🚀 "Starting the stack ..."
ui_step() {
  local number
  number="$(ui_step_number)"
  ui_log "== $number$2"
  if ((ui_fancy)); then
    printf '\n%s%s%s%s%s%s%s\n' "$(ui_emoji "$1")" "$ui_d" "$number" "$ui_r$ui_b" "$ui_cyan" "$2" "$ui_r"
  else
    echo "[$ui_tag] $number$2"
  fi
}

# A line of detail under a step.
ui_info() {
  ui_log "   $*"
  if ((ui_fancy)); then
    printf '   %s%s %s%s\n' "$ui_d" "$ui_s_dot" "$*" "$ui_r"
  else
    echo "[$ui_tag] $*"
  fi
}

# Something that went right.
ui_ok() {
  ui_log "ok $*"
  if ((ui_fancy)); then
    printf '   %s%s%s %s\n' "$ui_green" "$ui_s_ok" "$ui_r" "$*"
  else
    echo "[$ui_tag] $*"
  fi
}

ui_warn() {
  ui_log "WARNING $*"
  if ((ui_fancy)); then
    printf '   %s%s %s%s\n' "$ui_yellow" "$ui_s_warn" "$*" "$ui_r" >&2
  else
    echo "[$ui_tag] WARNING: $*" >&2
  fi
}

ui_die() {
  ui_log "ERROR $*"
  if ((ui_fancy)); then
    printf '\n%s%s%s Error:%s %s\n' "$ui_red" "$ui_b" "$ui_s_fail" "$ui_r" "$*" >&2
  else
    echo "[$ui_tag] ERROR: $*" >&2
  fi
  exit 1
}

# "4m 12s" for a number of seconds.
ui_duration() {
  if (($1 >= 60)); then
    printf '%dm %02ds' $(($1 / 60)) $(($1 % 60))
  else
    printf '%ds' "$1"
  fi
}

# While waiting: one line, rewritten in place, with a spinner and the time
# spent. Nothing off a terminal. ui_wait_done clears it.
ui_spin_i=0
ui_wait_tick() { # message seconds
  ((ui_fancy)) || return 0
  local frames="|/-\\"
  ((ui_utf8)) && frames='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
  local frame="${frames:ui_spin_i % ${#frames}:1}"
  ui_spin_i=$((ui_spin_i + 1))
  printf '\r\033[K   %s%s%s %s %s(%s)%s' "$ui_cyan" "$frame" "$ui_r" "$1" "$ui_d" "$(ui_duration "$2")" "$ui_r"
}
ui_wait_done() { ((ui_fancy)) && printf '\r\033[K' || true; }

# A progress bar on the waiting line: ui_progress_tick label done total seconds
ui_progress_tick() {
  ((ui_fancy)) || return 0
  local width=24 filled bar=""
  if (($3 > 0)); then
    filled=$(($2 * width / $3))
    local full='#' empty='-'
    ((ui_utf8)) && full='━' empty='─'
    local i
    for ((i = 0; i < width; i++)); do
      if ((i < filled)); then bar+="$full"; else bar+="$empty"; fi
    done
    printf '\r\033[K   %s%s%s%s%s %s %s%d/%d%s %s(%s)%s' "$ui_cyan" "${bar:0:filled}" "$ui_r$ui_d" \
      "${bar:filled}" "$ui_r" "$1" "$ui_b" "$2" "$3" "$ui_r" "$ui_d" "$(ui_duration "$4")" "$ui_r"
  else
    ui_wait_tick "$1" "$4"
  fi
}

# How far a command is, read from its output so far: "done total".
#   pull:  images pulled of the images being pulled ("<name> Pulling" and
#          "<name> Pulled" lines of `docker compose --progress plain pull`;
#          a layer's lines, "<id> Pulling fs layer", have more fields)
#   build: build steps finished of all steps. A BuildKit plain build names
#          each step when it starts ("#12 [api builder 3/9] RUN ...") and
#          reports it finished ("#12 DONE 2.1s" or "#12 CACHED"); the total
#          is the step count of each stage seen so far
#   other: nothing, a spinner only
ui_progress_of() { # kind file
  case "$1" in
    pull)
      awk 'NF == 2 && $2 == "Pulling" { seen[$1] = 1 } NF == 2 && $2 == "Pulled" { done[$1] = 1 }
        END { t = 0; d = 0; for (s in seen) t++; for (s in done) d++; print d, t }' "$2"
      ;;
    build)
      awk '
        /^#[0-9]+ \[/ && match($0, /[0-9]+\/[0-9]+\]/) {
          # The stage: everything in the brackets before "k/n".
          stage = substr($0, index($0, "[") + 1, RSTART - index($0, "[") - 1)
          n = substr($0, RSTART, RLENGTH - 1); sub(/^[0-9]+\//, "", n)
          total[stage] = n; step[$1] = stage
        }
        ($2 == "DONE" || $2 == "CACHED") && ($1 in step) && !($1 in finished) { finished[$1] = 1 }
        END {
          t = 0; d = 0
          for (s in total) t += total[s]
          for (v in finished) d++
          if (d > t) d = t
          print d, t
        }' "$2" 2>/dev/null || echo 0 0
      ;;
    *) echo 0 0 ;;
  esac
}

ui_run_interrupted() {
  if [[ -n "$ui_run_pid" ]]; then
    kill "$ui_run_pid" 2>/dev/null || true
    wait "$ui_run_pid" 2>/dev/null || true
    ui_wait_done
  fi
  [[ -z "${HEGEMONY_DEMO_LOG:-}" ]] || cat "$ui_run_out" >>"$HEGEMONY_DEMO_LOG"
  rm -f "$ui_run_out"
  ui_log "interrupted"
  printf '\n   Interrupted.\n' >&2
  exit 130
}

# Run a long, noisy command with its output in the log, showing one line
# with a spinner or a progress bar meanwhile. Off a terminal the output goes
# to the screen as well. On failure the last lines of the output are shown.
#   ui_run pull|build|spin "label" command ...
ui_run() {
  local kind="$1" label="$2"
  shift 2
  local out status=0
  out="$(mktemp)"
  ui_log "\$ $*"
  # A Ctrl-C keeps the output in the log and leaves no temporary file; on a
  # terminal it also stops the command, which runs in the background there.
  ui_run_pid="" ui_run_out="$out"
  trap ui_run_interrupted INT TERM
  if ! ((ui_fancy)); then
    "$@" 2>&1 | tee "$out" || status=$?
  else
    "$@" >"$out" 2>&1 &
    local started=$SECONDS progress
    ui_run_pid=$!
    while kill -0 "$ui_run_pid" 2>/dev/null; do
      read -r -a progress <<<"$(ui_progress_of "$kind" "$out")"
      ui_progress_tick "$label" "${progress[0]:-0}" "${progress[1]:-0}" $((SECONDS - started))
      sleep 0.2
    done
    wait "$ui_run_pid" || status=$?
    ui_wait_done
  fi
  trap - INT TERM
  [[ -z "${HEGEMONY_DEMO_LOG:-}" ]] || cat "$out" >>"$HEGEMONY_DEMO_LOG"
  if ((status != 0)) && ((ui_fancy)); then
    printf '   %sLast lines of the output:%s\n' "$ui_d" "$ui_r" >&2
    tail -n 15 "$out" | sed 's/^/     /' >&2
  fi
  rm -f "$out"
  return "$status"
}
