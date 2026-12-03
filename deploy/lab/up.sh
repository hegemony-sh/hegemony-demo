#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Bring the lab up, or back up: fetch the pinned inventory, build the router
# and server images, start everything, wait until every container is healthy
# and Gitea is seeded, then check that the network converged. Safe to run again.
set -euo pipefail

lab_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
lab="$lab_dir/lab.sh"

ui_tag=hegemony-lab
# shellcheck source=deploy/compose/ui.sh
source "$lab_dir/../compose/ui.sh"
die() { ui_die "$*"; }

"$lab_dir/fetch-inventory.sh"

# gitea-seed runs once and exits. `up --wait` counts any exited container as a
# failure, even with exit code 0, and on a restart the seed is done before the
# wait starts. So wait for the long-running services only, then run the seed
# and read its exit code with `wait`.
services=()
while IFS= read -r service; do
  [[ "$service" == gitea-seed ]] || services+=("$service")
done < <("$lab" config --services)

ui_step 🧪 "Starting the lab (routers, servers, Gitea, Mailpit, lab console) ..."
attempt=1
until ui_run build "Building and starting the lab" \
  "$lab" --progress plain up -d --build --quiet-pull --wait --wait-timeout "${HEGEMONY_LAB_WAIT_SECONDS:-300}" "${services[@]}"; do
  if (( attempt >= 3 )); then
    die "the lab did not start 3 times. See: deploy/lab/lab.sh ps   and docs/troubleshooting.md"
  fi
  ui_warn "Starting failed (attempt $attempt of 3); retrying in $((attempt * 10)) s ..."
  sleep $((attempt * 10))
  attempt=$((attempt + 1))
done

if ! ui_run spin "Seeding Gitea" "$lab" up -d --quiet-pull gitea-seed \
  || ! ui_run spin "Seeding Gitea" "$lab" wait gitea-seed; then
  die "seeding Gitea failed. See: deploy/lab/lab.sh logs gitea-seed"
fi
ui_ok "Lab started and Gitea seeded"

"$lab_dir/check.sh"
