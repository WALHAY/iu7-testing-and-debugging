# Лабораторная работа №7. Статический анализ

Detekt проверяет цикломатическую сложность, Lizard рассчитывает метрики Холстеда, ktfmt проверяет стиль. Для запуска нужны Python 3.9+ и JDK 25.

[Задание](docs/assignment.pdf) · [Отчёт и настройка Git hook](docs/lab07.md) · [Метрики](docs/lab07/metrics.md) · [Таблица CSV](docs/lab07/metrics.csv) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
./scripts/quality-check.sh
```

Команда `./scripts/install-hooks.sh` подключает проверку подготовленных к коммиту файлов этой лабораторной.

Исходная ветка GitLab `testing/lab07`, коммит `7052543`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
