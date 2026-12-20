#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
# Semgrep: project rules (.semgrep/rules) + registry packs, scanning product code only.
#
#   SEMGREP_OFFLINE=1  project rules only (registry packs need network)
#   SEMGREP_IMAGE=...  override the pinned image
#   SEMGREP_DOCKER_USER=UID:GID  override the user of the container (see docker_user below)
#   scripts/semgrep.sh --test   run the rule tests (.semgrep/rules/*.py|js|html)
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE="${SEMGREP_IMAGE:-semgrep/semgrep:1.190.0@sha256:7addb2e70ff1a67e571b3b5ace219c6148b3cb0ba533008a6e1cf5d6ef164402}"
mkdir -p reports

# The user of the container: the host's own, so that reports/semgrep.sarif is theirs. Where Docker runs without
# root (rootless), the container's root IS the host user and any other number is a sub-uid that cannot write the
# mounted checkout ("PermissionError: Permission denied: 'semgrep.sarif'"), so it runs as 0:0 there. 0:0 is
# only for a rootless daemon: on Docker with root it would leave root-owned files in the checkout.
docker_user() {
  if [ -n "${SEMGREP_DOCKER_USER:-}" ]; then
    printf '%s' "$SEMGREP_DOCKER_USER"
  elif docker info --format '{{.SecurityOptions}}' 2>/dev/null | grep -q 'name=rootless'; then
    printf '0:0'
  else
    printf '%s:%s' "$(id -u)" "$(id -g)"
  fi
}
USER_SPEC="$(docker_user)"

semgrep() {
  docker run --rm --user "$USER_SPEC" \
    -e HOME=/tmp -e SEMGREP_SEND_METRICS=off \
    -v "$PWD:/src" -w /src \
    "$IMAGE" semgrep "$@"
}

if [ "${1:-}" = "--test" ]; then
  semgrep --test --config .semgrep/rules .semgrep/rules --metrics=off --disable-version-check
  exit
fi

configs=(--config .semgrep/rules)
if [ "${SEMGREP_OFFLINE:-0}" != 1 ]; then
  configs+=(
    --config p/python --config p/security-audit --config p/owasp-top-ten
    --config p/javascript --config p/secrets --config p/xss
  )
fi

# Two generic registry rules cannot tell safe template output from unsafe, and inline waivers are
# forbidden in templates (tests/test_policy.py), so they are excluded here, by id, with the reason:
#  - var-in-href: every href in templates/ comes from a server-side constant table (/, /graphs/new,
#    /settings, ...), never from request data, and the CSP blocks javascript: navigation anyway.
#  - var-in-script-tag: the only template variable inside a <script> is the page boot block,
#    <script type="application/json">{{ boot|tojson }}</script>: tojson escapes < > & and ' so the
#    JSON cannot close the tag, and the type makes the browser treat it as data, never as code.
# The project rules (.semgrep/rules) still scan the templates, and tests/web/test_*policy*.py
# pin the boot block shape and ban |safe, innerHTML and inline handlers.
excluded=(
  --exclude-rule generic.html-templates.security.var-in-href.var-in-href
  --exclude-rule generic.html-templates.security.var-in-script-tag.var-in-script-tag
)

# Targets are product code; tests/, .semgrep/ and vendored assets are in .semgrepignore.
semgrep scan "${configs[@]}" "${excluded[@]}" \
  --metrics=off --disable-version-check --error --quiet \
  --sarif --output reports/semgrep.sarif \
  src scripts || status=$?

# Same scan, human readable (the SARIF run above is the machine report).
semgrep scan "${configs[@]}" "${excluded[@]}" --metrics=off --disable-version-check --error \
  src scripts
exit "${status:-0}"
