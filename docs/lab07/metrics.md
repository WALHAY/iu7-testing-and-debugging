# Метрики Kotlin — ЛР №7

Lizard 1.26.1, расширение halstead. Дата: 2026-11-23T21:22:10.877818+00:00.

Проверены 207 файлов и 627 функций, включая тесты и BDD. Максимальная CC: **10**, предел: **10**, нарушений: **0**.

SHA-256 исходников: 520655f686ba578c6db73588bda1c8a81644b3eb517a94f5b8df3a42287679f9.

Полные результаты и исходные счётчики n1, n2, N1, N2: [JSON](metrics.json), [CSV](metrics.csv). Холстед рассчитывается без порога: задание не задаёт предельных значений. Дополнительная проверка CC по Kotlin AST выполняется Detekt с тем же пределом 10.

## Функции с наибольшей цикломатической сложностью

| Функция | CC | V | D | E |
| --- | ---: | ---: | ---: | ---: |
| layers/ui/src/main/kotlin/git/walhay/modweave/config/JwtService.kt:58 isTokenValid | 10 | 540.48 | 14.19 | 7670.71 |
| layers/data-access/src/main/kotlin/git/walhay/modweave/api/auth/JdbcAuthenticationProtection.kt:27 check | 7 | 649.04 | 11.76 | 7635.81 |
| layers/ui/src/main/kotlin/git/walhay/modweave/config/JwtAuthenticationFilter.kt:23 doFilterInternal | 7 | 1344.89 | 15.89 | 21372.02 |
| src/e2e/kotlin/git/walhay/modweave/e2e/E2eMailConfiguration.kt:51 relaySettings | 7 | 785.33 | 15.72 | 12348.72 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/file/FileService.kt:20 uploadVersionFiles | 6 | 958.63 | 16.19 | 15520.61 |
| src/e2e/kotlin/git/walhay/modweave/e2e/AuthenticationSteps.kt:60 (anonymous) | 6 | 1635.83 | 16.69 | 27294.17 |
| layers/data-access/src/main/kotlin/git/walhay/modweave/api/storage/StorageCleanupProcessor.kt:28 runBatch | 5 | 734.71 | 16.96 | 12458.12 |
| layers/ui/src/main/kotlin/git/walhay/modweave/api/auth/http/AuthController.kt:113 tokenUser | 5 | 542.84 | 13.57 | 7367.14 |
| layers/ui/src/main/kotlin/git/walhay/modweave/util/ImageExtensionValidator.kt:13 isValid | 5 | 351.03 | 12.00 | 4212.42 |
| src/e2e/kotlin/git/walhay/modweave/e2e/AuthenticationSteps.kt:93 code | 5 | 818.84 | 12.55 | 10278.56 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/mod/ModService.kt:43 findModById | 4 | 242.50 | 9.29 | 2251.78 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/security/AccessSecurity.kt:52 isModOwnerOrAdmin | 4 | 326.98 | 9.88 | 3231.30 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/security/AccessSecurity.kt:72 isCollectionOwnerOrAdmin | 4 | 299.32 | 10.06 | 3011.91 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/security/AccessSecurity.kt:90 isCommentOwnerOrAdmin | 4 | 326.98 | 9.88 | 3231.30 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/user/UserService.kt:54 createUser | 4 | 720.40 | 11.89 | 8562.45 |
| layers/data-access/src/main/kotlin/git/walhay/modweave/api/auth/JdbcAuthenticationService.kt:102 changePassword | 4 | 632.19 | 12.07 | 7631.45 |
| layers/data-access/src/main/kotlin/git/walhay/modweave/api/auth/JdbcAuthenticationService.kt:121 validateNewPassword | 4 | 269.21 | 7.76 | 2090.35 |
| layers/ui/src/main/kotlin/git/walhay/modweave/util/ImageExtensionValidator.kt:25 (anonymous) | 4 | 288.44 | 12.00 | 3461.30 |
| src/e2e/kotlin/git/walhay/modweave/e2e/E2eMailConfiguration.kt:44 port | 4 | 262.57 | 9.84 | 2584.70 |
| src/test/kotlin/git/walhay/modweave/testutils/PostgresTestTemplate.kt:30 databaseProperties | 4 | 510.00 | 12.60 | 6426.00 |

## Функции с наибольшим объёмом Холстеда

| Функция | CC | V | D | E |
| --- | ---: | ---: | ---: | ---: |
| src/e2e/kotlin/git/walhay/modweave/e2e/AuthenticationSteps.kt:60 (anonymous) | 6 | 1635.83 | 16.69 | 27294.17 |
| src/e2e/kotlin/git/walhay/modweave/e2e/CucumberApplication.kt:68 properties | 2 | 1452.82 | 8.83 | 12828.71 |
| src/test/kotlin/git/walhay/modweave/regression/CollectionAndUploadTest.kt:27 `insert at index and delete persist the expected collection order` | 1 | 1369.66 | 14.57 | 19957.95 |
| layers/ui/src/main/kotlin/git/walhay/modweave/config/JwtAuthenticationFilter.kt:23 doFilterInternal | 7 | 1344.89 | 15.89 | 21372.02 |
| src/test/kotlin/git/walhay/modweave/repository/CollectionRepositoryTest.kt:113 `reordering and removing collection items survives reload` | 1 | 1327.35 | 10.93 | 14506.01 |
| src/test/kotlin/git/walhay/modweave/service/ModServiceTest.kt:142 `removes image when version creation fails` | 1 | 1310.28 | 10.43 | 13671.36 |
| src/test/kotlin/git/walhay/modweave/service/ModServiceTest.kt:97 `uploads mod and creates initial version` | 1 | 1298.83 | 8.63 | 11205.60 |
| src/test/kotlin/git/walhay/modweave/repository/JpaCollectionRepositoryTest.kt:24 `saves collection and maps entity` | 1 | 1184.70 | 13.30 | 15753.36 |
| src/test/kotlin/git/walhay/modweave/service/SupportingComponentsTest.kt:181 `access security allows authenticated owner` | 1 | 1134.17 | 9.87 | 11196.31 |
| src/test/kotlin/git/walhay/modweave/service/FileServiceTest.kt:17 `uploads and saves every version file` | 1 | 1044.11 | 12.82 | 13390.05 |
| src/test/kotlin/git/walhay/modweave/regression/ApiRoutingTest.kt:50 `versioned public endpoints allow guests and mutations require authentication` | 1 | 1038.25 | 6.04 | 6271.90 |
| src/e2e/kotlin/git/walhay/modweave/e2e/AuthenticationSteps.kt:585 prepareCaptcha | 1 | 1027.55 | 5.98 | 6146.93 |
| layers/data-access/src/main/kotlin/git/walhay/modweave/api/auth/JdbcAuthenticationService.kt:185 (anonymous) | 3 | 970.57 | 9.95 | 9659.08 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/file/FileService.kt:20 uploadVersionFiles | 6 | 958.63 | 16.19 | 15520.61 |
| src/test/kotlin/git/walhay/modweave/service/SupportingComponentsTest.kt:222 `access security denies missing resources` | 1 | 878.64 | 10.16 | 8928.10 |
| layers/business-logic/src/main/kotlin/git/walhay/modweave/api/mod/ModService.kt:85 uploadMod | 2 | 860.77 | 11.24 | 9672.30 |
| src/test/kotlin/git/walhay/modweave/service/SupportingComponentsTest.kt:105 `request DTOs convert to commands` | 1 | 857.87 | 6.00 | 5147.20 |
| src/test/kotlin/git/walhay/modweave/service/SupportingComponentsTest.kt:161 `jwt service validates token type and username` | 1 | 856.15 | 6.74 | 5767.76 |
| src/test/kotlin/git/walhay/modweave/regression/HttpAndValidationTest.kt:22 `game deletion binds path and comment creation has its own route` | 1 | 844.08 | 6.33 | 5345.83 |
| src/test/kotlin/git/walhay/modweave/integration/S3CompatibilityTest.kt:33 (anonymous) | 1 | 822.95 | 6.20 | 5102.28 |
