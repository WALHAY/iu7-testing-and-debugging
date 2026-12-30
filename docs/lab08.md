# Лабораторная работа №8 — интеграция ModWeave с Modrinth

Ветка `testing/lab08` создана от `testing/lab07`. Для согласования с преподавателем выбран публичный Modrinth API. На примере Sodium можно показать карточку, рекомендации и подбор стабильной сборки.

## Контракт и реализация

Клиент обращается к ModWeave по `GET /api/v1/integrations/modrinth/projects/{project}`. Приложение запрашивает `GET /v2/project/{id|slug}` на настроенном сервере и возвращает `id`, `slug`, `title` и `description`. Запрос передаёт `User-Agent: ModWeave-Lab08/1.0` и использует публичный метод. [Контракт Modrinth](https://docs.modrinth.com/api/operations/getproject/) · [Правила API](https://docs.modrinth.com/api/)

| Ответ ModWeave | Условие |
| --- | --- |
| `200 OK` | Внешняя система вернула карточку проекта |
| `404 Not Found` | Внешняя система не нашла проект |
| `502 Bad Gateway` | Запрос во внешнюю систему завершился ошибкой, истёк тайм-аут или получен пустой или некорректный ответ |

Адрес задаёт `MODRINTH_BASE_URL`, которую Spring подставляет в `modrinth.base-url`. Один и тот же контроллер использует `https://api.modrinth.com` в реальном режиме и `http://modrinth-mock:8080` внутри демонстрационной сети Compose. У HTTP-клиента тайм-аут соединения 3 секунды и тайм-аут запроса 5 секунд. [Контроллер](../layers/ui/src/main/kotlin/git/walhay/modweave/api/modrinth/http/ModrinthController.kt) · [Конфигурация](../src/main/resources/application.yaml) · [OpenAPI ModWeave](openapi.yaml)

WireMock сопоставляет метод, путь и `User-Agent`. Для `sodium` и `AANobbMI` он возвращает фиксированный JSON со значением `Sodium (WireMock)` в поле `title`. По этому полю можно увидеть, куда приложение отправило запрос. Testcontainers и Compose читают один каталог правил WireMock. [Правило карточки](../src/e2e/resources/lab08/modrinth/mappings/sodium.json) · [Compose](../docker/compose.lab08.yaml)

## Подбор совместимого релиза

Для Sodium под Minecraft 1.21.1 и Fabric отправьте запрос к запущенному ModWeave.

```sh
curl -fsS 'http://127.0.0.1:18080/api/v1/integrations/modrinth/projects/sodium/latest-release?gameVersion=1.21.1&loader=fabric'
```

ModWeave одним запросом читает `GET /v2/project/{id|slug}/version` с фильтрами `game_versions=["1.21.1"]` и `loaders=["fabric"]`. Из совместимых публикаций типа `release` выбирается самая свежая по `date_published`. Ответ содержит ID релиза, номер версии, поддерживаемые версии Minecraft, загрузчики, тип и дату публикации. [Контракт версий Modrinth](https://docs.modrinth.com/api/operations/getprojectversions/) · [OpenAPI ModWeave](openapi.yaml)

В WireMock более свежая бета соседствует с двумя стабильными релизами. Для указанной пары тест ожидает `0.6.2-mock`. Запрос с `gameVersion=1.8.9&loader=fabric` возвращает `404`, пустой загрузчик — `400`. В реальном режиме тест проверяет совместимость и тип релиза, а номер берётся из ответа Modrinth. [Список версий в WireMock](../src/e2e/resources/lab08/modrinth/mappings/sodium-versions.json) · [E2E](../src/e2e/kotlin/git/walhay/modweave/e2e/ModrinthE2ETest.kt)

## Похожие моды

Для рекомендаций по карточке Sodium отправьте запрос к запущенному ModWeave.

```sh
lab08_projects=http://127.0.0.1:18080/api/v1/integrations/modrinth/projects
lab08_filters='gameVersion=1.21.1&loader=fabric'
curl -fsS "$lab08_projects/sodium/recommendations?$lab08_filters" |
  jq 'map({slug, title, downloads})'
curl -fsS "$lab08_projects/iris/latest-release?$lab08_filters" |
  jq '{version_number, game_versions, loaders}'
```

ModWeave получает ID и категории исходного проекта, затем вызывает `GET /v2/search`. Поиск возвращает моды для выбранной версии Minecraft и загрузчика, которые разделяют хотя бы одну категорию с исходным модом. Modrinth сортирует их по скачиваниям. ModWeave запрашивает шесть результатов, исключает исходный проект по ID и отдаёт до пяти в том же порядке. При отсутствии категорий или совпадений ответ — `200 OK` с пустым массивом. [Контракт поиска Modrinth](https://docs.modrinth.com/api/operations/searchprojects/) · [OpenAPI ModWeave](openapi.yaml)

WireMock возвращает Sodium, Iris Shaders, Entity Culling, FerriteCore, Lithium и ImmediatelyFast. E2E проверяет пять рекомендаций в фиксированном порядке с Iris в начале. Отдельные проверки покрывают выдачу без исходного мода и поиск без совпадений. Сквозной тест выбирает Iris из ответа и получает через `latest-release` сборку `1.8.8-iris-mock`. [Выдача WireMock](../src/e2e/resources/lab08/modrinth/mappings/recommendations-search.json) · [E2E](../src/e2e/kotlin/git/walhay/modweave/e2e/ModrinthE2ETest.kt)

## Рекомендации по тегам

`GET /api/v1/mods/{modId}` отдаёт локальную карточку и массив `recommendations`. Для Minecraft ModWeave сопоставляет категории карточки с 19 тегами из PostgreSQL. Например, `technology` и «Индустриальные моды» ведут к одному тегу. Modrinth ищет моды с любым из совпавших тегов и сортирует их по скачиваниям. В карточку попадает до пяти результатов. При сбое поиска или отсутствии совпадений приходит пустой массив. Отдельные маршруты интеграции позволяют указать версию Minecraft и загрузчик. [SQL-справочник](../sql/lab08-modrinth-tags.sql) · [Контракт ModWeave](openapi.yaml)

## E2E локально и в GitLab

Тесты запускают ModWeave и обращаются к нему по HTTP. Проверяют локальную карточку `GET /api/v1/mods/{modId}` с рекомендациями из Modrinth, карточку Sodium, совместимый релиз и рекомендации, включая подбор для Create по `technology`. В mock-режиме дополнительно проверяются отсутствие совпавших тегов, справочник и ошибки выбора тега. [Сценарии E2E](../src/e2e/kotlin/git/walhay/modweave/e2e/ModrinthE2ETest.kt)

Задача `e2e` в `.gitlab-ci.yml` запускает оба набора тестов (`LAB08_LIVE_E2E=true`): 16 проверок с WireMock (`ModrinthMockE2ETest`) и 5 с реальным API Modrinth (`ModrinthLiveE2ETest`), включая обогащение локальной карточки рекомендациями. [Конфигурация CI](../.gitlab-ci.yml)

Общие E2E-сценарии отправляют HTTP-запрос в запущенный Spring Boot и проверяют карточку, рекомендации и подбор релиза. `ModrinthMockE2ETest` запускает WireMock в контейнере и проверяет фиксированные ответы и граничные случаи. `ModrinthLiveE2ETest` обращается из приложения к Modrinth. [E2E-сценарии](../src/e2e/kotlin/git/walhay/modweave/e2e/ModrinthE2ETest.kt)

Для локального прогона на macOS нужны JDK 25 и запущенный Docker.

```sh
export JAVA_HOME="$(/usr/libexec/java_home -v 25)"
./gradlew e2eTest --tests '*ModrinthMockE2ETest'
LAB08_LIVE_E2E=true MODRINTH_BASE_URL=https://api.modrinth.com \
  ./gradlew e2eTest --tests '*ModrinthLiveE2ETest'
```

В GitLab задача `e2e` передаёт `LAB08_LIVE_E2E=true` в Docker с Gradle. Результаты обоих режимов можно открыть на вкладке **Tests → e2e**, а JUnit XML сохраняется в артефактах задачи. [GitLab CI](../.gitlab-ci.yml) · [Прогоны ветки testing/lab08](https://git.iu7.bmstu.ru/kgi23u917/testing/-/pipelines?ref=testing%2Flab08)

## Демонстрация обоих режимов

Из каталога лабораторной настройте отдельный Compose-проект. Приложение слушает на локальном порту `18080`, а Docker назначает свободные порты инфраструктуре.

```sh
lab08_compose() {
  docker compose -p modweave-lab08-demo \
    -f docker/docker-compose.yaml -f docker/compose.lab08.yaml \
    --profile e2e --profile lab08-mock "$@"
}

export JWT_SECRET="$(openssl rand -base64 48)"
export E2E_PORT=127.0.0.1:18080 PUBLIC_BASE_URL=http://127.0.0.1:18080
export POSTGRES_PORT=127.0.0.1:0 REDIS_PORT=127.0.0.1:0 S3_PORT=127.0.0.1:0 MAILPIT_PORT=0
lab08_url=http://127.0.0.1:18080/api/v1/integrations/modrinth/projects/sodium

MODRINTH_BASE_URL=http://modrinth-mock:8080 lab08_compose up -d --build app modrinth-mock
curl --fail --silent --show-error --retry 20 --retry-all-errors --retry-delay 1 --max-time 10 "$lab08_url"

MODRINTH_BASE_URL=https://api.modrinth.com lab08_compose up -d --no-build app
lab08_compose stop modrinth-mock
curl --fail --silent --show-error --retry 20 --retry-all-errors --retry-delay 1 --max-time 10 "$lab08_url"

lab08_compose down --volumes
```

В первом ответе заголовок `Sodium (WireMock)`, во втором — `Sodium`. URL самого ModWeave одинаков в обоих запросах.

## Фиксированная нагрузка

`scripts/lab08-load.py` запускает `soak` из ЛР №4. В плане 30 секунд прогрева на 5 VU, 10 секунд подъёма до 10 VU и фиксированное плато на 10 VU. VU — виртуальный пользователь. Скрипт поднимает отдельный Docker-стенд, заполняет БД и подготавливает 2FA-сессии через Mailpit с тестовыми лимитами, как в ЛР №6. k6 выполняет прежние операции и после запроса карточки мода дополнительно читает `sodium` через ModWeave. Проверка `Sodium (WireMock)` подтверждает вызов заглушки в измеряемом контуре. [Сценарий k6](../loadtests/scenarios.js) · [Запуск нагрузки](../scripts/lab08-load.py)

```sh
# Прогон для демонстрации со 120 секундами фиксированной нагрузки
python3 scripts/lab08-load.py --steady-seconds 120
# Плато исходного сценария ЛР №4 на 1800 секунд
python3 scripts/lab08-load.py
```

Для отчёта берутся операции с тегом `phase=steady`. RPS равен числу операций на плато, делённому на его длительность. p95 — 95-й перцентиль времени ответа ModWeave по измерениям k6. Для расчёта используется функция ЛР №4 с линейной интерполяцией. `summary.json` содержит общие результаты и отдельно операции `modrinth` в `build/lab08/<запуск>/`. [Формула перцентиля](../loadtests/report.py)

### Замер с плато 120 секунд

8 декабря 2026 года на macOS в Docker Desktop выполнен прогон с 120 секундами плато и 10 VU. Вместе с прогревом и подъёмом нагрузки план занял 160 секунд. На плато были получены следующие значения.

| Операции | Запросы | Неожиданные ошибки | RPS | p50, мс | p95, мс |
| --- | ---: | ---: | ---: | ---: | ---: |
| Все | 6073 | 0 | 50,61 | 2,93 | 371,40 |
| ModWeave → WireMock | 868 | 0 | 7,23 | 2,99 | 4,28 |

В каждом успешном запросе интеграции проверено поле `title = Sodium (WireMock)`. [План](lab08/plan.json) · [Сводка](lab08/summary.json) · [Графики более поздних прогонов](../README.md#графики-grafana)

## Замер с плато 80 секунд и стресс-тест

`soak` длился 120 секунд. На плато 80 секунд при 10 VU прошло 582 запроса карточки Sodium без ошибок, p95 составил 4,28 мс. В `stress` длительностью 101 секунду нагрузка менялась `10 → 30 → 10`. На пике прошло 201 обращение за рекомендациями Create без ошибок, p95 составил 216,05 мс. Оба прогона использовали WireMock и объединены в один интерактивный дашборд Grafana (в стиле ЛР №6) с кнопками переключения сценариев, контейнеров и HTTP-операций. [Запросы](../measurements/lab08/experiment-20261208-145753-5319d0/requests-summary.csv) · [Ресурсы](../measurements/lab08/experiment-20261208-145753-5319d0/resources-summary.csv)

## Что показать на защите

1. Открыть внешний контракт и маршрут ModWeave, показать четыре поля ответа.
2. Для Minecraft 1.21.1 и Fabric запросить рекомендации Sodium в двух режимах. Показать порядок и исключение исходного проекта, затем подобрать сборку для выбранного мода.
3. Открыть **Tests → e2e** в GitLab и найти результаты mock и live.
4. Показать план `soak`, плато 10 VU и отдельные метрики запросов `modrinth`.
