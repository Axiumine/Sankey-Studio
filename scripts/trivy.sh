#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
# Trivy filesystem scan: vulnerable dependencies (uv.lock), secrets, IaC misconfigurations,
# forbidden licences. Config: trivy.yaml; accepted findings: .trivyignore.
#
#   TRIVY_OFFLINE=1  reuse the cached vulnerability DB (no network)
#   TRIVY_IMAGE=...  override the pinned image
#   TRIVY_DOCKER_USER=UID:GID  override the user of the container (see docker_user below)
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE="${TRIVY_IMAGE:-aquasec/trivy:0.75.0}"
mkdir -p reports .trivy-cache

# The user of the container, as in scripts/semgrep.sh: the host's own, so that reports/ and .trivy-cache are
# theirs. With rootless Docker the container's root IS the host user and any other number is a sub-uid that
# cannot write the mounted checkout, so it runs as 0:0 there, and only there.
docker_user() {
  if [ -n "${TRIVY_DOCKER_USER:-}" ]; then
    printf '%s' "$TRIVY_DOCKER_USER"
  elif docker info --format '{{.SecurityOptions}}' 2>/dev/null | grep -q 'name=rootless'; then
    printf '0:0'
  else
    printf '%s:%s' "$(id -u)" "$(id -g)"
  fi
}
USER_SPEC="$(docker_user)"

trivy() {
  docker run --rm --user "$USER_SPEC" \
    -e HOME=/tmp -e TRIVY_CACHE_DIR=/cache \
    -v "$PWD/.trivy-cache:/cache" -v "$PWD:/src" -w /src \
    "$IMAGE" "$@"
}

extra=()
if [ "${TRIVY_OFFLINE:-0}" = 1 ]; then
  extra+=(--skip-db-update --skip-java-db-update --offline-scan)
fi

# 1. SARIF report for dashboards / Qodana; never fails the run.
trivy fs --config trivy.yaml --format sarif --output reports/trivy.sarif --exit-code 0 \
  "${extra[@]+"${extra[@]}"}" .

# 2. Human readable table; exits non-zero on unfixed-ignored HIGH/CRITICAL findings.
trivy fs --config trivy.yaml "${extra[@]+"${extra[@]}"}" .
