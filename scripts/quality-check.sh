#!/usr/bin/env bash
set -Eeuo pipefail
project_dir="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$project_dir/scripts/quality-check.py" "$@"
