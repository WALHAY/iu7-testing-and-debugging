#!/usr/bin/env bash
set -Eeuo pipefail

stage="${1:?usage: ci-test.sh quality|unit|integration|e2e|observability|all|report|cleanup [Gradle arguments]}"
shift
export LAB02_RUN_ID="${LAB02_RUN_ID:-${CI_PIPELINE_ID:-local-$(date +%s)-$$}}"
[[ "$LAB02_RUN_ID" =~ ^[a-z0-9_-]+$ ]] || { echo 'Invalid LAB02_RUN_ID' >&2; exit 2; }
artifacts_root="${LAB02_ARTIFACTS_DIR:-$PWD/artifacts}"
mkdir -p "$artifacts_root"
artifacts_root="$(cd "$artifacts_root" && pwd)"
run_dir="$artifacts_root/$LAB02_RUN_ID"
history_dir="${LAB02_HISTORY_DIR:-$PWD/build/test-history}"

report() {
  python3 scripts/test-report.py report "$artifacts_root" "$LAB02_RUN_ID" "$history_dir"
}

if [[ "$stage" == report ]]; then
  report
  exit
fi
if [[ "$stage" == quality ]]; then
  exec ./scripts/ci-quality.sh "$@"
fi
if [[ "$stage" == cleanup && "${1:-}" == quality ]]; then
  exec ./scripts/ci-quality.sh cleanup
fi
if [[ "$stage" == observability ]]; then
  exec ./scripts/ci-observability.sh "$@"
fi
if [[ "$stage" == cleanup && "${1:-}" == observability ]]; then
  exec ./scripts/ci-observability.sh cleanup
fi
if [[ "$stage" == all ]]; then
  stage_pid=
  trap 'rc=$?; trap - EXIT; report || rc=1; exit "$rc"' EXIT
  stop_pipeline() {
    trap '' INT TERM
    if [[ -n "$stage_pid" ]]; then
      kill -TERM "$stage_pid" 2>/dev/null || true
      wait "$stage_pid" || true
    fi
    exit 143
  }
  trap stop_pipeline INT TERM
  for next in quality unit integration e2e; do
    LAB02_REPORT=0 "$0" "$next" "$@" &
    stage_pid=$!
    wait "$stage_pid"
    stage_pid=
  done
  exit
fi
cleanup_only=0
if [[ "$stage" == cleanup ]]; then
  cleanup_only=1
  stage="${1:?cleanup requires a stage}"
fi
case "$stage" in
  unit) task=unitTest ;;
  integration) task=integrationTest ;;
  e2e) task="${LAB05_E2E_TASK:-e2eTest}" ;;
  *) echo "Unknown stage: $stage" >&2; exit 2 ;;
esac

stage_dir="$run_dir/$stage"
mkdir -p "$stage_dir"
test_name="modweave-${LAB02_RUN_ID}-${stage}-tests"
test_image="${TEST_IMAGE:-modweave-tests:$LAB02_RUN_ID}"
report_dir=
if [[ "$stage" == e2e ]]; then
  case "$task" in
    e2eTest) report_dir=lab05 ;;
    e2eEmailTest) report_dir=lab05-email ;;
    e2eEmailAllTest) report_dir=lab05-email-all ;;
    *) echo "Unknown E2E task: $task" >&2; exit 2 ;;
  esac
fi

remove_labelled_resources() {
  local selector="$1" ids id kind
  ids="$(docker ps -aq --filter "label=$selector")" || return 1
  for id in $ids; do
    # Ryuk may remove a container concurrently; the final queries verify the result.
    docker rm -fv "$id" || echo "Container $id removal will be verified"
  done
  for kind in volume network; do
    ids="$(docker "$kind" ls -q --filter "label=$selector")" || return 1
    for id in $ids; do
      docker "$kind" rm "$id" || echo "$kind $id removal will be verified"
    done
  done
  ids="$(docker ps -aq --filter "label=$selector")" || return 1
  [[ -z "$ids" ]] || return 1
  for kind in volume network; do
    ids="$(docker "$kind" ls -q --filter "label=$selector")" || return 1
    [[ -z "$ids" ]] || return 1
  done
  echo "Verified no containers, volumes or networks remain for $selector"
}

cleanup() {
  local session
  # Remove only resources belonging to this run, even after SIGTERM or test failure.
  remove_labelled_resources "modweave.test-run=$LAB02_RUN_ID-$stage" || return 1
  if [[ -f "$stage_dir/testcontainers-session" ]]; then
    session="$(cat "$stage_dir/testcontainers-session")"
    [[ "$session" =~ ^[a-f0-9-]{36}$ ]] || return 1
    remove_labelled_resources "org.testcontainers.sessionId=$session" || return 1
  fi
}

if [[ "$cleanup_only" == 1 ]]; then
  cleanup >> "$stage_dir/cleanup.log" 2>&1
  # after_script also records an interrupted job whose EXIT trap never ran.
  if [[ -f "$stage_dir/status.json" ]]; then
    python3 scripts/test-report.py interrupted "$stage_dir" "$stage" "$LAB02_RUN_ID"
  fi
  exit
fi

started="$(date +%s)"
python3 scripts/test-report.py start "$stage_dir" "$stage" "$LAB02_RUN_ID" "$started"
finish() {
  local rc=$? file
  trap - EXIT
  trap '' INT TERM
  set +e
  if [[ "${trace_enabled:-0}" == 1 ]]; then
    docker stop --time 10 "$trace_name" > "$stage_dir/tracing/collector-stop.log" 2>&1
    python3 observability/tracing.py check "$stage_dir/tracing" || rc=1
  fi
  cleanup > "$stage_dir/cleanup.log" 2>&1
  if [[ "$?" != 0 ]]; then
    echo "Cleanup failed: $stage_dir/cleanup.log" >&2
    rc=1
  fi
  for file in build/test-results/"$task"/TEST-*.xml; do
    [[ ! -f "$file" ]] || cp "$file" "$stage_dir/"
  done
  if [[ -n "$report_dir" ]]; then
    for file in build/reports/"$report_dir"/cucumber.{html,json}; do
      [[ ! -f "$file" ]] || cp "$file" "$stage_dir/"
    done
  fi
  python3 scripts/test-report.py record "$stage_dir" "$stage" "$LAB02_RUN_ID" "$rc" "$started"
  rc=$?
  if [[ "${LAB02_REPORT:-1}" == 1 ]]; then
    report || rc=1
  fi
  echo "Stage $stage finished with exit code $rc; artifacts: $stage_dir"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Never publish stale results when image build, compilation or startup fails.
rm -f build/test-results/"$task"/TEST-*.xml "$stage_dir/testcontainers-session"
if [[ -n "$report_dir" ]]; then
  rm -f build/reports/"$report_dir"/cucumber.{html,json} "$stage_dir"/cucumber.{html,json}
fi
test_environment=(--env LAB02_STAGE_DIR=/artifacts)
verification_tasks=(--console=plain)
if [[ "$stage" == unit ]]; then
  python3 -m unittest discover -s scripts -p 'test_*.py'
  python3 -m unittest discover -s observability -p 'test_*.py'
  python3 -m unittest discover -s loadtests -p 'test_*.py'
elif [[ "$stage" == e2e ]]; then
  if [[ "${LAB06_TRACE:-false}" == true ]]; then
    trace_name="modweave-${LAB02_RUN_ID}-e2e-collector"
    trace_enabled=1
    python3 observability/tracing.py start "$stage_dir/tracing" "$trace_name" \
      "modweave.test-run=$LAB02_RUN_ID-$stage"
    trace_endpoint="$(cat "$stage_dir/tracing/endpoint")"
    test_environment+=(--network "$(cat "$stage_dir/tracing/network")"
      --env LAB06_TRACE_AGENT=/workspace/build/lab06-tooling/opentelemetry-javaagent.jar
      --env OTEL_SERVICE_NAME=modweave-e2e --env OTEL_TRACES_EXPORTER=otlp
      --env OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf --env "OTEL_EXPORTER_OTLP_ENDPOINT=$trace_endpoint"
      --env OTEL_TRACES_SAMPLER=always_on --env OTEL_METRICS_EXPORTER=none
      --env OTEL_LOGS_EXPORTER=none --env OTEL_BSP_SCHEDULE_DELAY=1000)
  fi
  test_environment+=(--env LAB05_TEST_PASSWORD --env PUBLIC_BASE_URL --env LAB08_LIVE_E2E)
  if [[ "$task" != e2eTest ]]; then
    : "${SMTP_PASSWORD:?Add SMTP_PASSWORD in GitLab CI/CD Variables}"
    for name in LAB05_EMAIL_TO SMTP_HOST SMTP_PORT SMTP_USERNAME SMTP_FROM SMTP_PASSWORD \
        SMTP_AUTH SMTP_SSL SMTP_STARTTLS; do
      test_environment+=(--env "$name")
    done
  fi
fi
docker build --file docker/test/Dockerfile --tag "$test_image" .
# Gradle's writable cache locks cannot coordinate across Docker PID/network namespaces.
gradle_cache="${GRADLE_CACHE_DIR:-$PWD/.gradle/docker}"
dependency_cache="${GRADLE_DEPENDENCY_CACHE_DIR:-$HOME/.gradle/caches}"
mkdir -p "$gradle_cache"
mkdir -p "$dependency_cache"
if [[ ! -d "$gradle_cache/wrapper" && -d "$HOME/.gradle/wrapper" ]]; then
  cp -R "$HOME/.gradle/wrapper" "$gradle_cache/wrapper"
fi
docker run --rm --name "$test_name" --label "modweave.test-run=$LAB02_RUN_ID-$stage" \
  --volume "$PWD:/workspace" --volume "$gradle_cache:/root/.gradle" \
  --volume "$dependency_cache:/dependency-cache:ro" --env GRADLE_RO_DEP_CACHE=/dependency-cache \
  --volume "$stage_dir:/artifacts" --volume /var/run/docker.sock:/var/run/docker.sock \
  --add-host host.docker.internal:host-gateway \
  --env TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal "${test_environment[@]}" \
  --workdir /workspace "$test_image" "$task" --rerun-tasks --no-daemon "$@" "${verification_tasks[@]}" \
  > "$stage_dir/stage.log" 2>&1 &
wait "$!"
