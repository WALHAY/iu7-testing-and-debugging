#!/usr/bin/env bash
set -Eeuo pipefail

base_url="${E2E_BASE_URL:-http://localhost:8080/api/v1}"
script_dir="$(cd "$(dirname "$0")" && pwd)"
artifacts_dir="${E2E_ARTIFACTS_DIR:-${CI_PROJECT_DIR:-.}/artifacts}"
mkdir -p "$artifacts_dir"
log_file="$artifacts_dir/e2e-http.log"
: > "$log_file"

started=$SECONDS
step='application readiness'
capture_pid=
finish() {
  local rc=$?
  trap - EXIT INT TERM
  set +e
  if [[ -n "$capture_pid" ]]; then
    kill -INT "$capture_pid"
    wait "$capture_pid" || rc=1
    tcpdump -nn -q -A -r "$artifacts_dir/e2e.pcap" > "$artifacts_dir/e2e-traffic.txt" 2>>"$log_file" || rc=1
    if [[ "$rc" == 0 ]]; then
      if ! python3 - "$artifacts_dir/e2e-traffic.txt" <<'PY'
import re
import sys
from pathlib import Path

traffic = Path(sys.argv[1]).read_text(errors="replace")
assert len(re.findall(r"(?:GET|POST|PATCH) /api/v1/[^\r\n]* HTTP/1.1", traffic)) == 6
assert len(re.findall(r"HTTP/1.1 200", traffic)) == 5
assert len(re.findall(r"HTTP/1.1 401", traffic)) == 1
PY
      then
        step='incomplete packet capture'
        rc=1
      fi
    fi
  fi
  python3 "$script_dir/test-report.py" case "$artifacts_dir/e2e.xml" e2e \
    "$rc" "$((SECONDS - started))" "$step" || rc=1
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

ready=0
for attempt in {1..60}; do
  if curl --silent --fail --max-time 2 "$base_url/games?page=0&size=1" >/dev/null; then
    ready=1
    break
  fi
  sleep 2
done
[[ "$ready" == 1 ]]

step='start packet capture'
tcpdump --immediate-mode -i eth0 -p -U -s 0 -Z root -w "$artifacts_dir/e2e.pcap" 'tcp port 8080' \
  > "$artifacts_dir/tcpdump.log" 2>&1 &
capture_pid=$!
for attempt in {1..50}; do
  [[ "$(cat "$artifacts_dir/tcpdump.log")" != *'listening on'* ]] || break
  kill -0 "$capture_pid"
  sleep 0.1
done
[[ "$(cat "$artifacts_dir/tcpdump.log")" == *'listening on'* ]]

user="e2e_$(python3 -c 'import uuid; print(uuid.uuid4().hex[:20])')"
password='e2e-password'
email="${user}@example.test"

request() {
  curl --fail-with-body --silent --show-error --verbose --max-time 20 \
    "$@" 2>>"$log_file"
}

step='register user'
request -X POST "$base_url/users" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=$user" \
  --data-urlencode "name=E2E User" \
  --data-urlencode "password=$password" \
  --data-urlencode "email=$email" \
  > "$artifacts_dir/e2e-register.json"

step='log in'
request -X POST "$base_url/auth/login" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=$user" \
  --data-urlencode "password=$password" \
  > "$artifacts_dir/e2e-login.json"

access_token="$(python3 - "$artifacts_dir/e2e-login.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    print(json.load(stream)["accessToken"])
PY
)"

step='list games'
request "$base_url/games?page=0&size=5" > "$artifacts_dir/e2e-games.json"

step='reject profile update without authentication'
status="$(curl --silent --show-error --verbose --max-time 20 -X PATCH "$base_url/users" \
  --data-urlencode 'name=Unauthorized' --output "$artifacts_dir/e2e-unauthorized.json" \
  --write-out '%{http_code}' 2>>"$log_file")"
[[ "$status" == 401 ]]

step='update profile with access token'
request -X PATCH "$base_url/users" -H "Authorization: Bearer $access_token" \
  --data-urlencode 'name=E2E Updated' > "$artifacts_dir/e2e-update.json"

step='read and validate persisted profile'
request -H "Authorization: Bearer $access_token" \
  "$base_url/users/$user" > "$artifacts_dir/e2e-user.json"

python3 - "$artifacts_dir" "$user" <<'PY'
import json
import sys
from pathlib import Path

root, username = Path(sys.argv[1]), sys.argv[2]
def body(name):
    return json.loads((root / f"e2e-{name}.json").read_text())
assert body("register")["username"] == username
assert body("register")["name"] == "E2E User"
assert body("login")["accessToken"] and body("login")["refreshToken"]
assert isinstance(body("games")["content"], list)
assert body("games")["totalElements"] >= 0
for name in ("update", "user"):
    assert body(name)["username"] == username
    assert body(name)["name"] == "E2E Updated"
PY

step='registration, login, catalog, authorization and persisted profile'
echo "E2E scenario completed for $user"
