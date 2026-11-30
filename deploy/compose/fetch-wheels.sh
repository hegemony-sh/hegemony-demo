#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Rexonix s.r.o.
# SPDX-FileContributor: Jakub Trávník <jakub.travnik@gmail.com>
#
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Download the plugin wheels platform.env pins into deploy/compose/plugin-wheels/
# and check each against its sha256. A wheel already there with the right
# digest is kept. The directory ends up holding exactly the pinned wheels.
#
# The wheels come from PyPI's file host only (files.pythonhosted.org), which
# needs no token; any other URL in platform.env is refused.
set -euo pipefail

compose_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd -- "$compose_dir/../.." && pwd)"
out="$compose_dir/plugin-wheels"

die() { echo "fetch-wheels.sh: $*" >&2; exit 1; }
command -v curl >/dev/null || die "curl is required"
if command -v sha256sum >/dev/null; then
  sha256() { sha256sum "$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null; then
  sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }
else
  die "sha256sum or shasum is required"
fi

wheels="$(sed -n 's/^HEGEMONY_PLUGIN_WHEELS=//p' "$root/platform.env" | tail -n 1 | tr -d '"')"
[[ -n "$wheels" ]] || die "no HEGEMONY_PLUGIN_WHEELS in platform.env"

mkdir -p "$out"
keep=()
for pair in $wheels; do
  sha="${pair%%@*}"
  url="${pair#*@}"
  [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || die "not a sha256: $sha"
  [[ "$url" == https://files.pythonhosted.org/packages/*.whl ]] \
    || die "not a PyPI wheel URL (https://files.pythonhosted.org/packages/...whl): $url"
  name="${url##*/}"
  [[ "$name" =~ ^[A-Za-z0-9_.+-]+\.whl$ ]] || die "not a wheel file name: $name"
  keep+=("$name")
  if [[ -f "$out/$name" && "$(sha256 "$out/$name")" == "$sha" ]]; then
    echo "plugin wheel $name: present"
    continue
  fi
  part="$out/.$name.part"
  echo "plugin wheel $name: downloading"
  # No -L: files.pythonhosted.org serves the file itself, so a redirect could
  # only lead off that host. Not following it leaves the redirect body behind,
  # which the sha256 check below then refuses. -q (first) skips ~/.curlrc,
  # which could turn redirects back on.
  if ! curl -q -fsS --proto '=https' -o "$part" "$url"; then
    rm -f "$part"
    die "download failed: $url"
  fi
  if [[ "$(sha256 "$part")" != "$sha" ]]; then
    rm -f "$part"
    die "checksum mismatch: $url"
  fi
  mv -f "$part" "$out/$name"
done

# Anything else would be installed too: remove it.
for file in "$out"/*.whl; do
  [[ -e "$file" ]] || continue
  name="${file##*/}"
  if [[ " ${keep[*]} " != *" $name "* ]]; then
    echo "plugin wheel $name: not pinned, removing"
    rm -f "$file"
  fi
done
