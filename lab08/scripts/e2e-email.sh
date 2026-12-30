#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "$project_dir"

test_task=e2eEmailTest
if [[ "${1:-}" == --all ]]; then
  test_task=e2eEmailAllTest
  shift
fi

if [[ -f .env.e2e.local ]]; then
  set -a
  source .env.e2e.local
  set +a
fi

: "${LAB05_EMAIL_TO:?Set LAB05_EMAIL_TO in .env.e2e.local}"
: "${SMTP_HOST:?Set SMTP_HOST in .env.e2e.local}"

if [[ "${SMTP_AUTH:-true}" == true && -z "${SMTP_PASSWORD:-}" ]]; then
  if [[ ! -t 0 ]]; then
    printf 'Set SMTP_PASSWORD in .env.e2e.local or run this script in a terminal.\n' >&2
    exit 2
  fi
  read -r -s -p 'Пароль приложения Яндекса для почты: ' SMTP_PASSWORD
  printf '\n'
  export SMTP_PASSWORD
fi

if [[ -x /usr/libexec/java_home ]]; then
  export JAVA_HOME="$(/usr/libexec/java_home -v 25)"
fi

exec ./gradlew --no-daemon --console=plain "$test_task" "$@"
