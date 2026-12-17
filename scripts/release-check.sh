#!/usr/bin/env bash
# Usage: scripts/release-check.sh FLAKE CHANNEL
#
# Builds FLAKE's releaseChecks.<system>.* with its nixpkgs set to CHANNEL. Prints
# "release <name>" for each that builds, else "held <name> [<days since>]".
# Bash 3.2 (macOS runners): no mapfile, no expansion of an empty array.
set -euo pipefail

flake="$1" channel="$2"
system=$(nix eval --raw --impure --expr builtins.currentSystem)
today=$(date -u +%s)
holds=$(nix eval --json "$flake#releaseChecks.$system" --override-input nixpkgs "$channel" \
  --apply 'builtins.mapAttrs (_: check: { since = check.nixHolds.since or null; })' 2>/dev/null || true)

if [[ -z $holds || $holds == null ]]; then
  names_json=$(nix eval --json "$flake#releaseChecks.$system" --override-input nixpkgs "$channel" \
    --apply 'builtins.attrNames' 2>/dev/null) || {
    echo "cannot evaluate $flake#releaseChecks.$system" >&2
    exit 1
  }
  holds='{}'
  while IFS= read -r name; do
    since=$(nix eval --json "$flake#releaseChecks.$system.\"$name\".nixHolds.since" \
      --override-input nixpkgs "$channel" 2>/dev/null || echo "null")
    holds=$(jq --arg n "$name" --argjson s "$since" '.[$n] = {since: $s}' <<<"$holds")
  done < <(jq -r '.[]' <<<"$names_json")
fi
names=()
while IFS= read -r name; do
  names+=("$name")
done < <(jq -r 'keys[]' <<<"$holds")
((${#names[@]})) || exit 0
for name in "${names[@]}"; do
  since=$(jq -r --arg n "$name" '.[$n].since // empty' <<<"$holds")
  days=""
  # jq, not date -d: BSD date on macOS runners has no -d. A malformed date
  # leaves the age out with a warning instead of stopping the check.
  if [[ -n $since ]]; then
    if start=$(jq -nr --arg s "$since" '$s | strptime("%Y-%m-%d") | mktime' 2>/dev/null); then
      days=$(((today - start) / 86400))
    else
      echo "::warning::$name: since \"$since\" is not a YYYY-MM-DD date, so its age is unknown" >&2
    fi
  fi
  if nix build --no-link "$flake#releaseChecks.$system.\"$name\"" --override-input nixpkgs "$channel" >&2; then
    echo "release $name"
  else
    echo "held $name${days:+ $days}"
  fi
done
