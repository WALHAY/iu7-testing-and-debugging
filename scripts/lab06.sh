#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."
# The CI shell runner needs no host JDK; compile with the existing test image.
image="modweave-lab06-build:${CI_PIPELINE_ID:-local}"
docker build -f docker/test/Dockerfile -t "$image" .
cache="${GRADLE_CACHE_DIR:-$PWD/.gradle/docker}"
mkdir -p "$cache"
docker run --rm -v "$PWD:/workspace" -v "$cache:/root/.gradle" \
  -v "${GRADLE_DEPENDENCY_CACHE_DIR:-$HOME/.gradle/caches}:/dependency-cache:ro" \
  -e GRADLE_RO_DEP_CACHE=/dependency-cache "$image" --no-daemon --console=plain bootJar
exec python3 observability/run.py --skip-build "$@"
