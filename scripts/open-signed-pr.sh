#!/usr/bin/env bash
# Usage: scripts/open-signed-pr.sh BRANCH TITLE BODY [--draft] PATH...
#
# Resets BRANCH to main and commits PATH... (a missing PATH is deleted) via GraphQL
# createCommitOnBranch, so GitHub signs it with no key in CI. Then opens a PR with
# squash auto-merge, or a draft (--draft). Fails if main moved since EXPECTED_BASE
# (when set, the commit PATH... were computed on). Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail

branch="$1" title="$2" body="$3"
shift 3
draft=false
if [[ ${1:-} == --draft ]]; then
  draft=true
  shift
fi
repo="${GITHUB_REPOSITORY:?}"

main_sha=$(gh api "repos/$repo/git/ref/heads/main" --jq .object.sha)
if [[ -n ${EXPECTED_BASE:-} && $main_sha != "$EXPECTED_BASE" ]]; then
  echo "open-signed-pr.sh: main moved from $EXPECTED_BASE to $main_sha" >&2
  exit 1
fi
if gh api "repos/$repo/git/ref/heads/$branch" >/dev/null 2>&1; then
  gh api -X PATCH "repos/$repo/git/refs/heads/$branch" -f sha="$main_sha" -F force=true >/dev/null
else
  gh api "repos/$repo/git/refs" -f ref="refs/heads/$branch" -f sha="$main_sha" >/dev/null
fi

tmp_b64=$(mktemp)
trap 'rm -f "$tmp_b64"' EXIT

additions='[]' deletions='[]'
for path in "$@"; do
  if [[ -e $path ]]; then
    # Files, not arguments: a file's base64 can be longer than one argument may be.
    base64 <"$path" | tr -d '\n' >"$tmp_b64"
    additions=$(jq --arg p "$path" --rawfile c "$tmp_b64" '. + [{path: $p, contents: $c}]' <<<"$additions")
  else
    deletions=$(jq --arg p "$path" '. + [{path: $p}]' <<<"$deletions")
  fi
done

jq -n \
  --arg repo "$repo" --arg branch "$branch" --arg sha "$main_sha" --arg headline "$title" \
  --slurpfile additions <(printf '%s' "$additions") --argjson deletions "$deletions" \
  --arg query 'mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }' \
  '{query: $query, variables: {input: {
      branch: {repositoryNameWithOwner: $repo, branchName: $branch},
      message: {headline: $headline},
      expectedHeadOid: $sha,
      fileChanges: {additions: $additions[0], deletions: $deletions}
  }}}' | gh api graphql --input - >/dev/null

# Resetting the branch makes it identical to main for an instant, and GitHub
# sometimes closes an open PR for it right then; reopen it instead. A PR closed
# by hand is reopened too: the change is still due.
state=$(gh pr list --head "$branch" --state all --limit 1 --json state --jq '.[0].state // empty')
if [[ $state == CLOSED ]]; then
  gh pr reopen "$branch"
elif [[ $state != OPEN ]]; then
  if $draft; then
    gh pr create --draft --title "$title" --body "$body" --head "$branch" --base main
  else
    gh pr create --title "$title" --body "$body" --head "$branch" --base main
  fi
fi
if ! $draft; then
  gh pr merge "$branch" --auto --squash \
    || { echo "cannot turn on auto-merge for $branch: allow auto-merge in $repo's settings" >&2; exit 1; }
fi
