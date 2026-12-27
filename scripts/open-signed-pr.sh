#!/usr/bin/env bash
# Usage: scripts/open-signed-pr.sh BRANCH TITLE BODY [--draft] PATH...
#
# Resets BRANCH to the repository's default branch (or BASE_BRANCH) and commits
# PATH... (a missing PATH is deleted) via GraphQL createCommitOnBranch, so GitHub
# signs it with no key in CI. Then opens a PR with squash auto-merge, or a draft
# (--draft); a PR an earlier run opened gets this run's title and body. Fails if
# the base moved since EXPECTED_BASE (when set, the commit PATH... were computed
# on). Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail

# An entry's name allows what a branch name doesn't: "..", a trailing "." or
# ".lock". Those dots become "=", which no name has, so distinct names keep
# distinct branches. (Other characters only come from a hand-edited file.)
branch=${1//[^A-Za-z0-9_+.\/-]/-}
[[ $branch != *.lock ]] || branch="${branch%.lock}=lock"
while [[ $branch == *..* ]]; do branch=${branch/../=.}; done
[[ $branch != *. ]] || branch="${branch%.}="
title="$2" body="$3"
shift 3
draft=false
if [[ ${1:-} == --draft ]]; then
  draft=true
  shift
fi
repo="${GITHUB_REPOSITORY:?}"

base="${BASE_BRANCH:-$(gh api "repos/$repo" --jq .default_branch)}"
main_sha=$(gh api "repos/$repo/git/ref/heads/$base" --jq .object.sha)
if [[ -n ${EXPECTED_BASE:-} && $main_sha != "$EXPECTED_BASE" ]]; then
  echo "open-signed-pr.sh: $base moved from $EXPECTED_BASE to $main_sha" >&2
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

# Returns 0 when the new PR body lists any NixOS module not already recorded in
# the existing PR body (preferring the deterministic marker comment, falling
# back to the legacy Draft line for PRs created before the marker existed).
has_new_modules() {
  jq -ne --arg old "$1" --arg new "$2" '
    def modules:
      gsub("\r"; "")
      | ((capture("(?m)^[ \t]*<!-- nix-detour-modules:[ \t]*(?<m>[^\n]*?)[ \t]*-->[ \t]*$").m)
        // (capture("(?m)^Draft: the NixOS module\\(s\\) (?<m>[^\n]+?) come from this entry too\\.").m)
        // "")
      | split(",")
      | map(gsub("^\\s+|\\s+$"; ""))
      | map(select(length > 0))
      | unique;
    (($new | modules) - ($old | modules)) | length > 0
  ' >/dev/null
}

# Resetting the branch makes it identical to its base for an instant, and GitHub
# sometimes closes an open PR for it right then; reopen it instead. A PR closed
# by hand is reopened too: the change is still due.
# no-link: GitHub closes a PR whose head has nothing to merge by design.
pr_json=$(gh pr list --head "$branch" --state all --limit 1 --json state,isDraft,body)
state=$(jq -r '.[0].state // empty' <<<"$pr_json")
is_draft=$(jq -r '.[0].isDraft // false' <<<"$pr_json")
existing_body=$(jq -r '.[0].body // empty' <<<"$pr_json")
if [[ $state == CLOSED ]]; then
  gh pr reopen "$branch"
  state=OPEN
fi
if [[ $state == OPEN ]]; then
  # Convert an existing ready PR back to draft when --draft brings modules the
  # PR didn't already list, before updating the body so a failed conversion
  # doesn't record the new modules as already seen. Keep it ready when all new
  # modules were already listed (maintainers migrated them and marked it ready).
  if $draft && [[ $is_draft != true ]] && has_new_modules "$existing_body" "$body"; then
    gh pr ready --undo "$branch" >/dev/null
  fi
  # The PR of an earlier run: it describes that run's change (another pin),
  # and may target another base than the one its branch was just rebuilt on.
  gh pr edit "$branch" --base "$base" --title "$title" --body "$body" >/dev/null
elif $draft; then
  gh pr create --draft --title "$title" --body "$body" --head "$branch" --base "$base"
else
  gh pr create --title "$title" --body "$body" --head "$branch" --base "$base"
fi
if ! $draft; then
  gh pr merge "$branch" --auto --squash \
    || { echo "cannot turn on auto-merge for $branch: allow auto-merge in $repo's settings" >&2; exit 1; }
fi
