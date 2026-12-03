#!/usr/bin/env bash
# The repo's checks. Exit 0 only when the branch is fit to review.
#
# The gate runs this script from the main checkout with the job's worktree as
# the working directory. Keep it fast, deterministic and non-interactive: no
# watch modes, no prompts, nothing that rewrites files.
#
# Each block runs once its part of the repo exists (CLAUDE.md "Commands"), so
# the checks grow with the milestones.
set -euo pipefail

ran=0

if [[ -f pyproject.toml ]]; then
  ran=1
  uv sync --frozen
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy .
  uv run pytest -q
fi

if [[ -f web/package.json ]]; then
  ran=1
  (
    cd web
    npm ci --prefer-offline --no-audit --no-fund
    npm run lint --if-present
    npm run typecheck --if-present
    npm test --if-present -- --run
    npm run build
  )
fi

if [[ $ran -eq 0 ]]; then
  echo "checks.sh: no pyproject.toml or web/package.json yet; nothing to check."
fi
