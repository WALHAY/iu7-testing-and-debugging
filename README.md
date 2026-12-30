# Лабораторная работа №4. Нагрузочное тестирование

Пять сценариев k6, по три повтора. Отчёт показывает задержки, пропускную способность и использование ресурсов. Короткий прогон требует Docker Compose и Python 3.

[Методика и выводы](docs/lab04-review.md) · [Интерактивный отчёт](docs/lab04/index.html) · [Статистика](docs/lab04/summary.json) · [Аудит](docs/lab04/audit.json) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
python3 loadtests/run.py --scenario all --repeats 1 --scale 0.02 --ramp-vus 5 10 --stress-vus 20
```

Для полного эксперимента выполните `python3 loadtests/run.py`. Отчёт по последнему прогону собирается командой `python3 loadtests/report.py build/lab04 --latest`.

Исходная ветка GitLab `testing/lab04`, коммит `a122bc0`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
