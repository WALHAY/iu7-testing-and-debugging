#!/usr/bin/env bash
set -Eeuo pipefail

export LAB02_RUN_ID="${LAB02_RUN_ID:-${CI_PIPELINE_ID:-local-$(date +%s)-$$}}"
[[ "$LAB02_RUN_ID" =~ ^[a-z0-9_-]+$ ]] || { echo 'Invalid LAB02_RUN_ID' >&2; exit 2; }
artifacts_root="${LAB02_ARTIFACTS_DIR:-$PWD/artifacts}"
mkdir -p "$artifacts_root"
artifacts_root="$(cd "$artifacts_root" && pwd)"
stage_dir="$artifacts_root/$LAB02_RUN_ID/quality"
mkdir -p "$stage_dir"

cleanup() {
  local ids id
  ids="$(docker ps -aq --filter "label=modweave.test-run=$LAB02_RUN_ID-quality")" || return 1
  for id in $ids; do
    docker rm -f "$id" || return 1
  done
  ids="$(docker ps -aq --filter "label=modweave.test-run=$LAB02_RUN_ID-quality")" || return 1
  [[ -z "$ids" ]]
}

if [[ "${1:-}" == cleanup ]]; then
  cleanup >> "$stage_dir/cleanup.log" 2>&1
  if [[ -f "$stage_dir/status.json" ]]; then
    python3 scripts/test-report.py interrupted "$stage_dir" quality "$LAB02_RUN_ID"
  fi
  exit
fi

started="$(date +%s)"
python3 scripts/test-report.py start "$stage_dir" quality "$LAB02_RUN_ID" "$started"
finish() {
  local rc=$?
  trap - EXIT
  trap '' INT TERM
  set +e
  cleanup > "$stage_dir/cleanup.log" 2>&1 || rc=1
  python3 scripts/test-report.py record "$stage_dir" quality "$LAB02_RUN_ID" "$rc" "$started"
  rc=$?
  if [[ "${LAB02_REPORT:-1}" == 1 ]]; then
    python3 scripts/test-report.py report "$artifacts_root" "$LAB02_RUN_ID" \
      "${LAB02_HISTORY_DIR:-$PWD/build/test-history}" || rc=1
  fi
  echo "Stage quality finished with exit code $rc; artifacts: $stage_dir"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

./scripts/quality-check.sh --docker --output "$stage_dir"
