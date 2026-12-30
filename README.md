# Лабораторная работа №8. Интеграция с Modrinth

Получение карточки проекта, выбор совместимой версии и рекомендации по категориям и тегам. Команда запускает сценарии с WireMock в Docker.

[Задание](docs/assignment.pdf) · [Отчёт и запуск с реальным API](docs/lab08.md) · [План нагрузки](docs/lab08/plan.json) · [Результаты](docs/lab08/summary.json) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
./gradlew e2eTest --tests "*ModrinthMockE2ETest"
```

## Графики Grafana

Для просмотра 19 панелей с данными прогона от 15 декабря нужны Docker Compose и Python 3.

```sh
python3 measurements/lab08/publish.py --replay measurements/lab08/experiment-20261215-135224-fb4ab6
```

[Прогон 15 декабря, 20 VU](measurements/lab08/experiment-20261215-135224-fb4ab6/requests-summary.csv) · [Прогон 8 декабря, 10 VU и стресс-тест](measurements/lab08/experiment-20261208-145753-5319d0/requests-summary.csv)

Описание интеграции и стресс-теста дополнено по отчёту из коммита `d91df93` в GitLab.

Исходная ветка GitLab `testing/lab08`, коммит `85900c9`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
