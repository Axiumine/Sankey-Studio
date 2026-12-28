#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
# Run Qodana (Ultimate Plus) on this project. It runs on a `vX.Y.Z` tag in the release workflow (where
# QODANA_TOKEN comes from Infisical through OIDC, docs/release.md) and by hand with `make qodana`.
#
# The licence token QODANA_TOKEN is read into THIS process only: from Infisical when this machine is
# set up for it (the INFISICAL_* settings, scripts/qodana_token.py), else from the environment or .env
# (see .env.example). It is never printed, never written to a file and never put on a command line;
# the qodana CLI picks it up from the environment. Results upload to Qodana Cloud when the token is valid.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env ]; then
  set -a
  # shellcheck source=/dev/null
  . ./.env
  set +a
fi

# Infisical (the SDK, in the `infisical` dependency group) answers first when the INFISICAL_* settings are
# all set, in the environment, in .env or in the .env of the main working tree (a worktree has none of
# its own): its token wins over the environment and .env. With no such setting, or when its folder holds
# no QODANA_TOKEN, those stay as they are. A connection that is set but fails stops the run: an old token
# in .env must not hide a refused identity. Status 3 of the helper means "nothing to use there".
from_infisical() {
  local status=0
  # UV_LOCKED=0: the hooks set UV_LOCKED=1, which uv warns about next to --no-project
  UV_LOCKED=0 uv run --no-project --python 3.14 python scripts/qodana_token.py --configured || status=$?
  [ "$status" -eq 0 ] || return "$status"
  uv run --locked --only-group infisical python scripts/qodana_token.py
}
infisical_status=0
infisical_token="$(from_infisical)" || infisical_status=$?
case "$infisical_status" in
  0) QODANA_TOKEN="$infisical_token" ;;
  3) ;;
  *)
    echo "QODANA_TOKEN could not be read from Infisical (see above); fix the INFISICAL_* settings or unset them." >&2
    exit 2
    ;;
esac
unset infisical_token infisical_status INFISICAL_URL INFISICAL_CLIENT_ID INFISICAL_CLIENT_SECRET \
  INFISICAL_PROJECT_ID INFISICAL_ENVIRONMENT INFISICAL_SECRET_PATH INFISICAL_TIMEOUT_SECONDS

if [ -z "${QODANA_TOKEN:-}" ]; then
  echo "QODANA_TOKEN is not set: put it in Infisical (INFISICAL_* settings) or in .env (see .env.example)." >&2
  exit 2
fi
export QODANA_TOKEN
# `qodana.sh --check` (make preflight-qodana): the token is there, which is all the hook gate asks
# before it starts the long checks.
if [ "${1:-}" = "--check" ]; then
  exit 0
fi

RESULTS=reports/qodana
SCRATCH=.qodana
# A fresh, empty venv directory every run: uv must never have to delete a mount point. The mount
# targets must exist before docker starts, or docker would create them owned by root.
rm -rf "$SCRATCH/venv"
mkdir -p "$RESULTS" "$SCRATCH/venv" "$SCRATCH/empty" .venv

args=(
  scan
  --linter qodana-python
  --image "${QODANA_IMAGE:-jetbrains/qodana-python:2026.2}"
  --project-dir .
  --results-dir "$RESULTS/results"
  --report-dir "$RESULTS/report"
  --print-problems
  --skip-pull
)
# Python environment. The container user has no writable HOME and the host .venv points at host
# paths (its interpreter is a symlink into ~/.local/share/uv), so Qodana cannot use it. The
# `bootstrap` in qodana.yaml builds a fresh Python 3.14 venv with `uv sync` inside the container;
# it lands in .qodana/venv on the host, mounted over /data/project/.venv (the host .venv is shadowed,
# never modified) and QODANA_PYTHON_PATH tells the IDE which interpreter it is. uv's cache and
# managed interpreter live in Qodana's own cache dir (/data/cache), so later runs are fast.
args+=(
  --volume "$PWD/$SCRATCH/venv:/data/project/.venv"
  --env QODANA_PYTHON_PATH=/data/project/.venv/bin/python
)

# mutmut's copy of the sources (mutants/src/sankey_studio/...) ends in the same paths as src/, so the
# coverage importer matches the measured files to the copy, which the analysis excludes, and then
# reports that no coverage was computed. An empty directory hides the copy from the container.
if [ -d mutants ]; then
  args+=(--volume "$PWD/$SCRATCH/empty:/data/project/mutants")
fi

# Import the coverage that `make cov` measured. Only the Cobertura XML is handed over: the binary
# .coverage file needs a Python interpreter to be converted, and the html report is noise. coverage.py
# records the host checkout as <source>, which does not exist in the container (the project is
# mounted at /data/project), so that one element is rewritten in a throw-away copy.
COVERAGE_DIR="$SCRATCH/code-coverage"
rm -rf "$COVERAGE_DIR"
if [ -f reports/coverage/coverage.xml ]; then
  mkdir -p "$COVERAGE_DIR"
  sed 's#<source>[^<]*</source>#<source>/data/project</source>#' \
    reports/coverage/coverage.xml >"$COVERAGE_DIR/coverage.xml"
  args+=(--coverage-dir "$COVERAGE_DIR")
else
  echo "reports/coverage/coverage.xml is missing: run 'make cov' first, or the coverage gate fails." >&2
fi

exec qodana --disable-update-checks "${args[@]}" "$@"
