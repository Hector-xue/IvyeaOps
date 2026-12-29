#!/usr/bin/env bash
# Match the tagged snapshot to its merged PR and the latest CI result on that exact head.
set -euo pipefail
[[ "$TAG" =~ ^v[0-9]+[.][0-9]+[.][0-9]+$ ]]
sha=$(git rev-parse "refs/tags/$TAG^{commit}")
test "$sha" = "$(git rev-parse HEAD)"
test "$sha" = "$GITHUB_SHA"
git merge-base --is-ancestor "$sha" origin/main
test "$(cat VERSION)" = "$TAG"
repo="repos/$GITHUB_REPOSITORY"
head=$(gh api "$repo/commits/$sha/pulls" |
  jq -er --arg sha "$sha" --arg repo "$GITHUB_REPOSITORY" '
    [.[] | select(.merged_at and .merge_commit_sha == $sha and
      .base.ref == "main" and .base.repo.full_name == $repo) | .head.sha]
    | if length == 1 then .[0] else error("expected one merged PR") end')
[[ "$head" =~ ^[0-9a-f]{40}$ ]]
test "$(gh api "$repo/git/commits/$head" --jq .tree.sha)" = "$(git rev-parse 'HEAD^{tree}')"
gh api "$repo/actions/workflows/ci.yml/runs?event=pull_request&head_sha=$head&per_page=1" |
  jq -er --arg head "$head" '.workflow_runs[0] |
    select(.event == "pull_request" and .head_sha == $head and .conclusion == "success") | .html_url'
