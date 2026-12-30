#!/bin/sh
# Keep the cgroup alive until the host has captured the final resource samples.
set -u
lab06_results_dir="${LAB06_RESULTS_DIR:-/results}"
lab06_workload_pid=
stop() {
  if [ -n "$lab06_workload_pid" ]; then
    kill -TERM "$lab06_workload_pid" 2>/dev/null || true
    wait "$lab06_workload_pid" 2>/dev/null || true
  fi
  exit 143
}
trap stop INT TERM
"$@" &
lab06_workload_pid=$!
wait "$lab06_workload_pid"
lab06_exit_code=$?
lab06_workload_pid=
printf '%s\n' "$lab06_exit_code" > "$lab06_results_dir/k6-exit-code.tmp"
mv "$lab06_results_dir/k6-exit-code.tmp" "$lab06_results_dir/k6-exit-code"
while [ ! -f "$lab06_results_dir/k6-release" ]; do
  sleep 0.1
done
exit "$lab06_exit_code"
