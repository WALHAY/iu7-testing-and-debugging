# Лабораторная работа №5. BDD и аутентификация

Сценарии Cucumber проверяют вход с кодом по почте, CAPTCHA, восстановление пароля и отзыв JWT. Локальный запуск использует Docker и Mailpit.

[Задание](docs/assignment.pdf) · [Отчёт и настройка SMTP](docs/lab05.md) · [Сценарии Gherkin](src/e2e/resources/features/authentication.feature) · [Результаты Cucumber](docs/lab05/index.html) · [OpenAPI](docs/openapi.yaml)

## Запуск

```sh
./gradlew e2eTest
```

Исходная ветка GitLab `testing/lab05`, коммит `822b42a`. [Все работы](https://github.com/WALHAY/iu7-testing-and-debugging/tree/main)
