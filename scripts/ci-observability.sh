#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")/.."

export LAB02_RUN_ID="${LAB02_RUN_ID:-${CI_PIPELINE_ID:-local-$(date +%s)-$$}}"
[[ "$LAB02_RUN_ID" =~ ^[a-z0-9_-]+$ ]] || { echo 'Invalid LAB02_RUN_ID' >&2; exit 2; }
artifacts_root="${LAB02_ARTIFACTS_DIR:-$PWD/artifacts}"
mkdir -p "$artifacts_root"
artifacts_root="$(cd "$artifacts_root" && pwd)"
stage_dir="$artifacts_root/$LAB02_RUN_ID/observability"
mkdir -p "$stage_dir"

cleanup() {
  if [[ -f "$stage_dir/report/grafana-runtime.json" ]]; then
    python3 observability/grafana.py down "$stage_dir/report"
  fi
}

if [[ "${1:-}" == cleanup ]]; then
  cleanup >> "$stage_dir/cleanup.log" 2>&1
  if [[ -f "$stage_dir/status.json" ]]; then
    python3 scripts/test-report.py interrupted "$stage_dir" observability "$LAB02_RUN_ID"
  fi
  exit
fi

started="$(date +%s)"
active_pid=
phase=setup
: > "$stage_dir/stage.log"
exec > >(tee -a "$stage_dir/stage.log") 2>&1
python3 scripts/test-report.py start "$stage_dir" observability "$LAB02_RUN_ID" "$started"
finish() {
  local rc=$?
  trap - EXIT
  trap '' INT TERM
  set +e
  if [[ "$rc" != 0 ]]; then
    echo "Failed phase: $phase (exit code $rc)"
  fi
  cleanup >> "$stage_dir/cleanup.log" 2>&1 || rc=1
  echo 'Preserving full measurements outside the CI checkout...'
  python3 observability/artifacts.py preserve "$stage_dir" || rc=1
  if [[ ! -f "$stage_dir/observability.xml" && -f "$stage_dir/report/summary.json" ]]; then
    python3 observability/ci.py "$stage_dir/report" "$stage_dir/observability.xml" || rc=1
  fi
  python3 scripts/test-report.py record "$stage_dir" observability "$LAB02_RUN_ID" "$rc" "$started"
  rc=$?
  if [[ "${LAB02_REPORT:-1}" == 1 ]]; then
    python3 scripts/test-report.py report "$artifacts_root" "$LAB02_RUN_ID" \
      "${LAB02_HISTORY_DIR:-$PWD/build/test-history}" || rc=1
  fi
  echo "Stage observability finished with exit code $rc; artifacts: $stage_dir"
  exit "$rc"
}
stop() {
  trap '' INT TERM
  if [[ -n "$active_pid" ]]; then
    kill -TERM "$active_pid" 2>/dev/null || true
    wait "$active_pid" || true
  fi
  exit 143
}
trap finish EXIT
trap stop INT TERM

step() {
  phase="$1"
  shift
  local step_started step_rc
  step_started="$(date +%s)"
  echo "Starting phase: $phase"
  "$@" &
  active_pid=$!
  if wait "$active_pid"; then
    step_rc=0
  else
    step_rc=$?
  fi
  active_pid=
  echo "Finished phase: $phase (exit code $step_rc, $(( $(date +%s) - step_started )) s)"
  return "$step_rc"
}

# Each retry starts fresh reports while retaining earlier raw experiments.
cleanup >> "$stage_dir/cleanup.log" 2>&1
rm -rf "$stage_dir/report"
rm -f "$stage_dir/observability.xml" "$stage_dir/stage.xml"
step observability-tests python3 -m unittest discover -s observability -p 'test_*.py'
step load-tests python3 -m unittest discover -s loadtests -p 'test_*.py'
step python-runtime python3 --version
if [[ -n "${LAB06_REPLAY_MANIFEST:-}" ]]; then
  step report-replay python3 observability/replay.py "$LAB06_REPLAY_MANIFEST" \
    --raw "$stage_dir/raw" --report "$stage_dir/report"
else
  step workload-matrix ./scripts/lab06.sh --scenario all --repeats 1 --scale 0.02 --ramp-vus 5 10 --stress-vus 20 \
    --output "$stage_dir/raw" --report "$stage_dir/report" "$@"
fi
step grafana-verification python3 observability/grafana.py up "$stage_dir/report" --ephemeral
step junit-gate python3 observability/ci.py "$stage_dir/report" "$stage_dir/observability.xml"
