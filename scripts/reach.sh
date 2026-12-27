#!/usr/bin/env bash
# Usage: scripts/reach.sh FLAKE HOLDS [--build]
#
# For each nixDetourTargets target that evaluates, the holds in HOLDS that it
# still has unheld (watch.nix's unreached): a derivation with the held
# package's name that isn't the held one, from a package set the holds
# overlay doesn't reach (the hold can't fix it) or an override of the held one.
#
# Prints "unreached <name> <target> <drv> <works|unproven>" and "unchecked
# <target> <reason>" for a target it couldn't check. One works when it is
# built or cached already, or builds here (only with --build, and only for
# this system). NIX_DETOUR_ARGS, NIX_DETOUR_OVERRIDE and NIX_DETOUR_SYSTEMS as
# for update.sh.
set -uo pipefail

(($# >= 2)) || { echo "Usage: scripts/reach.sh FLAKE HOLDS [--build]" >&2; exit 1; }
flake="$1"
holds="$2"
build=false
[[ ${3:-} != --build ]] || build=true
here=$(dirname "$(realpath "$0")")
read -ra extra <<<"${NIX_DETOUR_ARGS:-} ${NIX_DETOUR_OVERRIDE:-}"
tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
names=$(jq -c 'keys' "$holds") || exit 1
[[ $names != "[]" ]] || exit 0
native=$(nix eval --raw --impure --expr builtins.currentSystem)
read -ra systems <<<"${NIX_DETOUR_SYSTEMS:-}"
((${#systems[@]})) || systems=("$native")

# Whether derivation $1 (of $system) works as it is.
works() {
  local plan
  plan=$(nix build "${extra[@]}" --dry-run "$1^*" 2>&1) || return 1
  grep -qF "$1" <<<"$plan" || return 0
  $build && [[ $system == "$native" ]] && nix build "${extra[@]}" --fallback --no-link "$1^*" >&2
}

for system in "${systems[@]}"; do
  out="$flake#nixDetourTargets.$system"
  targets=$(nix eval "${extra[@]}" --json "$out" --apply builtins.attrNames 2>/dev/null) || {
    # The old nix-holds output name, as in update.sh.
    out="$flake#nixHoldsTargets.$system"
    targets=$(nix eval "${extra[@]}" --json "$out" --apply builtins.attrNames 2>/dev/null) || continue
  }
  mapfile -t list < <(jq -r '.[]' <<<"$targets")
  for target in "${list[@]}"; do
    # A target that fails to evaluate is update.sh's to report.
    drv=$(nix eval "${extra[@]}" --raw "$out.\"$target\".target.drvPath" 2>/dev/null) || continue
    # An empty closure would read as "every hold reaches".
    if ! nix-store -qR "$drv" >"$tmp/closure.txt" 2>"$tmp/err"; then
      echo "unchecked $target closure query failed: $(tail -1 "$tmp/err")"
      continue
    fi
    grep '\.drv$' "$tmp/closure.txt" | jq -Rsc 'split("\n") | map(select(. != ""))' >"$tmp/closure.json"
    found=$(NIX_DETOUR_WATCH_NIX="$here/../watch.nix" NIX_DETOUR_NAMES="$names" NIX_DETOUR_CLOSURE="$tmp/closure.json" \
      nix eval "${extra[@]}" --impure --json "$out.\"$target\".pkgs" --apply 'pkgs:
        (import (/. + builtins.getEnv "NIX_DETOUR_WATCH_NIX") { inherit (pkgs) lib; }).unreached {
          inherit pkgs;
          names = builtins.fromJSON (builtins.getEnv "NIX_DETOUR_NAMES");
          closure = builtins.fromJSON (builtins.readFile (builtins.getEnv "NIX_DETOUR_CLOSURE"));
        }' 2>"$tmp/err" | jq -r 'to_entries[] | .key as $n | .value[] | "\($n) \(.)"') || {
      echo "unchecked $target $(tail -1 "$tmp/err")"
      continue
    }
    while read -r name dup; do
      [[ -n $name ]] || continue
      if works "$dup" </dev/null; then state=works; else state=unproven; fi
      echo "unreached $name $target $dup $state"
    done <<<"$found"
  done
done
