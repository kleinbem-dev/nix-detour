#!/usr/bin/env bash
# Usage: scripts/comment.sh REPORT
#
# Keeps one comment with the update action's report (the file REPORT) on pull
# request PR, per KEY (the flake and input that were checked): written or
# updated after each check, removed when the check was skipped (MOVED is
# false: the PR no longer moves the input). A check that failed (OUTCOME isn't
# success) says so instead of leaving an older report. Only a bot's comments
# are touched, and copies that two runs at once left are removed.
# Environment: PR, MOVED, OUTCOME, KEY, RUN_URL, GH_TOKEN (pull requests
# write) and GITHUB_REPOSITORY.
set -euo pipefail

report="${1:-}"
repo="${GITHUB_REPOSITORY:?}"
marker="<!-- nix-detour update: ${KEY:-} -->"
comments="repos/$repo/issues/$PR/comments"
# A variable first, so a failed call stops the script; the marker as a JSON
# string, since KEY is the caller's text.
found=$(gh api "$comments" --paginate \
  --jq ".[] | select(.user.type == \"Bot\" and (.body | startswith($(jq -n --arg m "$marker" '$m')))) | .id")
ids=()
while IFS= read -r id; do
  [[ -z $id ]] || ids+=("$id")
done <<<"$found"

remove() {
  local id
  for id in "$@"; do gh api -X DELETE "repos/$repo/issues/comments/$id" >/dev/null; done
}
if [[ ${MOVED:-} == false ]]; then
  ((${#ids[@]} == 0)) || remove "${ids[@]}"
  exit 0
fi
((${#ids[@]} <= 1)) || remove "${ids[@]:1}"

if [[ ${OUTCOME:-} == success && -s $report ]]; then
  text=$(<"$report")
else
  text="The check did not finish, so there is no report for this commit."
fi
body="$marker
nix-detour's check of this PR:

$text${RUN_URL:+

Run: $RUN_URL}"
if ((${#ids[@]})); then
  gh api -X PATCH "repos/$repo/issues/comments/${ids[0]}" -f body="$body" >/dev/null
else
  gh api "$comments" -f body="$body" >/dev/null
fi
