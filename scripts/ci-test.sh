#!/usr/bin/env bash
set -Eeuo pipefail

stage="${1:?usage: ci-test.sh unit|integration|e2e|all|report|cleanup [Gradle arguments]}"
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
  for next in unit integration e2e; do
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
  e2e) task= ;;
  *) echo "Unknown stage: $stage" >&2; exit 2 ;;
esac

stage_dir="$run_dir/$stage"
mkdir -p "$stage_dir"
project="modweave-${LAB02_RUN_ID}-e2e"
test_name="modweave-${LAB02_RUN_ID}-${stage}-tests"
test_image="${TEST_IMAGE:-modweave-tests:$LAB02_RUN_ID}"
export COMPOSE_PROJECT_NAME="$project"
# Random published ports also allow two E2E stacks on the same Docker host.
export POSTGRES_PORT=0 S3_PORT=0 REDIS_PORT=0 E2E_PORT=0
export DB_NAME=production DB_USER=username DB_PASSWORD=password
compose=(docker compose -f docker/docker-compose.yaml --profile e2e)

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
  if [[ "$stage" == e2e ]]; then
    "${compose[@]}" logs --no-color > "$stage_dir/app.log" 2>&1
    "${compose[@]}" down --volumes --remove-orphans || return 1
    remove_labelled_resources "com.docker.compose.project=$project" || return 1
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
  cleanup > "$stage_dir/cleanup.log" 2>&1
  if [[ "$?" != 0 ]]; then
    echo "Cleanup failed: $stage_dir/cleanup.log" >&2
    rc=1
  fi
  if [[ -n "$task" ]]; then
    for file in build/test-results/"$task"/TEST-*.xml; do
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

if [[ -n "$task" ]]; then
  # Never publish stale XML when image build, compilation or container startup fails.
  rm -f build/test-results/"$task"/TEST-*.xml
fi
docker build --file docker/test/Dockerfile --tag "$test_image" .
if [[ "$stage" == e2e ]]; then
  "${compose[@]}" up --build --detach
  docker run --rm --name "$test_name" --label "modweave.test-run=$LAB02_RUN_ID-$stage" \
    --network "${project}_mynetwork" --volume "$stage_dir:/artifacts" \
    --env E2E_BASE_URL=http://app:8080/api/v1 --env E2E_ARTIFACTS_DIR=/artifacts \
    --entrypoint /workspace/scripts/e2e.sh "$test_image" > "$stage_dir/stage.log" 2>&1 &
else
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
    --env TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal --env LAB02_STAGE_DIR=/artifacts \
    --workdir /workspace "$test_image" "$task" --rerun-tasks --no-daemon "$@" \
    > "$stage_dir/stage.log" 2>&1 &
fi
wait "$!"
