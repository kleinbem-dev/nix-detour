#!/usr/bin/env bash
# Usage: scripts/reach.sh FLAKE HOLDS [--build]
#
# For each nixDetourTargets target that evaluates, the holds in HOLDS that it
# still has unheld (watch.nix's unreached): a derivation with the held
# package's name that isn't the held one, from a package set the holds
# overlay doesn't reach (the hold can't fix it) or an override of the held one.
#
# Prints "unreached <name> <works|unproven> <drv> <target>" (the target last,
# it can have spaces) and "unchecked <target> <reason>" for a target it
# couldn't check. One works when it is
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
native=$(nix eval --raw --impure --expr builtins.currentSystem) || {
  echo "unchecked targets can't evaluate the current system"
  exit 1
}
read -ra systems <<<"${NIX_DETOUR_SYSTEMS:-}"
((${#systems[@]})) || systems=("$native")

# Whether derivation $1 (of $system) works as it is.
works() {
  local plan outs path cached=true
  plan=$(nix build "${extra[@]}" --dry-run "$1^*" 2>&1) || return 1
  outs=$(nix-store -q --outputs "$1") && [[ -n $outs ]] || return 1
  # Each output is there or in the plan's fetches. That no build is planned
  # says nothing: --quiet in the arguments hides the plan.
  while read -r path; do
    nix-store --check-validity "$path" 2>/dev/null || grep -qF "$path" <<<"$plan" || cached=false
  done <<<"$outs"
  $cached && return 0
  $build && [[ $system == "$native" ]] && nix build "${extra[@]}" --fallback --no-link "$1^*" >&2
}

declare -A states=()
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
      # Once per derivation: nix would build a failing one again for each target.
      if [[ -z ${states[$dup]:-} ]]; then
        if works "$dup" </dev/null; then states[$dup]=works; else states[$dup]=unproven; fi
      fi
      echo "unreached $name ${states[$dup]} $dup $target"
    done <<<"$found"
  done
done
