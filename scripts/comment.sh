#!/usr/bin/env bash
# Usage: scripts/comment.sh REPORT
#
# Keeps one comment with the update action's report (the file REPORT) on pull
# request PR: written or updated while MOVED is true, removed once the PR no
# longer moves INPUT. Copies that two runs at once left are removed too.
# Environment: PR, MOVED, INPUT, RUN_URL, GH_TOKEN (pull
# requests write) and GITHUB_REPOSITORY.
set -euo pipefail

report="${1:-}"
repo="${GITHUB_REPOSITORY:?}"
marker='<!-- nix-detour update -->'
comments="repos/$repo/issues/$PR/comments"
# Not `| head -1`: it would end gh early, a failure under pipefail.
ids=$(gh api "$comments" --paginate --jq ".[] | select(.body | startswith(\"$marker\")) | .id")
id=${ids%%$'\n'*}

remove() {
  local i
  for i in "$@"; do gh api -X DELETE "repos/$repo/issues/comments/$i"; done
}
# Unquoted on purpose: one id per word.
# shellcheck disable=SC2086
if [[ ${MOVED:-} != true ]]; then
  remove $ids
  exit 0
else
  remove ${ids#"$id"}
fi
[[ -s $report ]] || { echo "comment.sh: no report at $report" >&2; exit 1; }
body="$marker
This PR moves \`${INPUT:-nixpkgs}\`. nix-detour's check:

$(<"$report")${RUN_URL:+

Run: $RUN_URL}"
if [[ -n $id ]]; then
  gh api -X PATCH "repos/$repo/issues/comments/$id" -f body="$body" >/dev/null
else
  gh api "$comments" -f body="$body" >/dev/null
fi
