# Лабораторная работа №2. Интеграционные тесты и CI

Проверки PostgreSQL и S3 через Testcontainers, сквозной HTTP-сценарий и сводный отчёт GitLab CI. Для запуска нужны Docker Compose, Bash и Python 3.

[Инструкция по CI](docs/lab02.md) · [Чек-лист для защиты](docs/lab02-checklist.md) · [Сценарий E2E](scripts/e2e.sh) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
./scripts/ci-test.sh all
```

Скрипт запускает этапы `unit → integration → e2e → report`. Путь к итоговому HTML-отчёту выводится в терминале.

Исходная ветка GitLab `testing/lab02`, коммит `e44c546`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
