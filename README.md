# Лабораторная работа №3. Сравнение JPA и JDBC

JMH сравнивает Hibernate и SQL на четырёх сценариях работы с PostgreSQL. Для повторения нужны Docker и Python 3. В отчёте сохранены результаты 100 независимых прогонов.

[Интерактивный отчёт](docs/lab03/report.html) · [Данные в JSON, gzip](docs/lab03/report.json.gz) · [Сценарии JMH](benchmarks/src/main/java/lab03/RepositoryBenchmark.java) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
python3 benchmarks/run.py --iterations 5
python3 benchmarks/report.py
```

Для просмотра скачайте HTML и откройте его в браузере. Новый отчёт создаётся в `build/lab03/results/`. Параметр `--iterations 100` задаёт число прогонов полного эксперимента.

Исходная ветка GitLab `testing/lab03`, коммит `2897ec6`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
