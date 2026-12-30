# Лабораторная работа №6. Трассировка и ресурсы

OpenTelemetry и Tempo позволяют проследить исполнение запроса. Grafana показывает нагрузку и расход ресурсов при разных режимах логирования и трассировки. Для просмотра сохранённых данных нужны Docker Compose и Python 3.

[Задание](docs/assignment.pdf) · [Методика](docs/lab06.md) · [Отчёт](docs/lab06/index.html) · [Трассы](docs/lab06/traces.html) · [Сохранённые эксперименты](docs/lab06/saved/) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
python3 observability/grafana.py up docs/lab06 --port 0
```

Для остановки выполните `python3 observability/grafana.py down docs/lab06`. Новую серию измерений запускает `./scripts/lab06.sh`.

Исходная ветка GitLab `testing/lab06`, коммит `2b751d3`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
