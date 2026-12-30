#!/usr/bin/env bash
set -Eeuo pipefail
project_dir="$(cd "$(dirname "$0")/.." && pwd)"
prefix="$(git -C "$project_dir" rev-parse --show-prefix)"
git -C "$project_dir" config --local core.hooksPath "${prefix}.githooks"
chmod +x "$project_dir/.githooks/pre-commit" "$project_dir/scripts/quality-check.sh"
echo 'Lab07 pre-commit hook installed. Checks run for every commit; --no-verify skips them.'
