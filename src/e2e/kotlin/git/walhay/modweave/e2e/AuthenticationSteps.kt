package git.walhay.modweave.e2e

import io.cucumber.java.After
import io.cucumber.java.Scenario
import io.cucumber.java.ru.*
import java.io.ByteArrayInputStream
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.security.MessageDigest
import java.time.Duration
import java.util.Base64
import java.util.UUID
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import javax.imageio.ImageIO
import org.junit.jupiter.api.Assertions.*
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.web.server.LocalServerPort
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.security.crypto.password.PasswordEncoder
import tools.jackson.databind.JsonNode
import tools.jackson.databind.json.JsonMapper

class AuthenticationSteps {
  @LocalServerPort private var port: Int = 0
  @Autowired private lateinit var jdbc: JdbcTemplate
  @Autowired private lateinit var encoder: PasswordEncoder
  private val http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build()
  private val json = JsonMapper.builder().build()
  private var username = ""
  private var email = ""
  private var password = ""
  private var originalPassword = ""
  private var nextPassword = randomSecret()
  private var challenge = ""
  private var previousChallenge = ""
  private var access = ""
  private var refresh = ""
  private var recoveryChallenge = ""
  private var recoveryCode = ""
  private var result: HttpResponse<String>? = null
  private var concurrentStatuses = emptyList<Int>()
  private val releasedMessages = mutableSetOf<String>()
  private val attemptedMessages = mutableSetOf<String>()
  private val wrongCode = "invalid-code"
  private var captchaId = ""
  private var captchaAnswer = ""

  private fun request(
      path: String,
      params: Map<String, String> = emptyMap(),
      token: String? = null,
      method: String = "POST",
      forwarded: String? = null,
  ): HttpResponse<String> {
    val body =
        params.entries.joinToString("&") { (k, v) ->
          "${URLEncoder.encode(k, Charsets.UTF_8)}=${URLEncoder.encode(v, Charsets.UTF_8)}"
        }
    val builder =
        HttpRequest.newBuilder(URI("http://127.0.0.1:$port/api/v1$path"))
            .timeout(Duration.ofSeconds(20))
            .header("Content-Type", "application/x-www-form-urlencoded")
    if (token != null) builder.header("Authorization", "Bearer $token")
    if (forwarded != null) builder.header("X-Forwarded-For", forwarded)
    builder.method(
        method,
        if (method == "GET") HttpRequest.BodyPublishers.noBody()
        else HttpRequest.BodyPublishers.ofString(body))
    return http.send(builder.build(), HttpResponse.BodyHandlers.ofString())
  }

  private fun payload(): JsonNode = json.readTree(result!!.body())

  private fun status(code: Int) = assertEquals(code, result!!.statusCode(), "HTTP status")

  private fun mailbox(path: String, method: String = "GET"): JsonNode {
    val response =
        http.send(
            HttpRequest.newBuilder(URI(CucumberApplication.mailboxUrl + path))
                .timeout(Duration.ofSeconds(10))
                .method(method, HttpRequest.BodyPublishers.noBody())
                .build(),
            HttpResponse.BodyHandlers.ofString())
    assertEquals(200, response.statusCode(), "SMTP inbox HTTP status")
    return if (method == "DELETE" || response.body().isBlank()) json.createObjectNode()
    else json.readTree(response.body())
  }

  private fun code(id: String): String {
    repeat(50) {
      val messages = mailbox("/api/v1/messages")["messages"]
      for (message in messages) {
        val messageId = message["ID"].asString()
        val detail = mailbox("/api/v1/message/$messageId")
        if (detail["To"].any { it["Address"].asString() == email } &&
            detail["Text"].asString().contains("challengeId=$id")) {
          validateEmail(detail)
          val value =
              Regex("code=([0-9]{6})").find(detail["Text"].asString())?.groupValues?.get(1)
                  ?: error("Email did not contain a six-digit code")
          release(messageId)
          return value
        }
      }
      Thread.sleep(100)
    }
    error("Confirmation email did not arrive in the local SMTP inbox")
  }

  private fun release(messageId: String) {
    if (!CucumberApplication.mailConfiguration.enabled || messageId in releasedMessages) return
    check(attemptedMessages.add(messageId)) {
      "A previous SMTP attempt did not confirm delivery; automatic retries are disabled"
    }
    val response =
        http.send(
            HttpRequest.newBuilder(
                    URI("${CucumberApplication.mailboxUrl}/api/v1/message/$messageId/release"))
                .timeout(Duration.ofSeconds(60))
                .header("Content-Type", "application/json")
                .POST(
                    HttpRequest.BodyPublishers.ofString(
                        json.writeValueAsString(mapOf("To" to listOf(email)))))
                .build(),
            HttpResponse.BodyHandlers.ofString())
    assertEquals(200, response.statusCode(), smtpFailureMessage(response))
    releasedMessages.add(messageId)
  }

  private fun smtpFailureMessage(response: HttpResponse<String>): String {
    var detail = response.body()
    val secrets =
        listOf(
            System.getenv("SMTP_PASSWORD").orEmpty(),
            password,
            originalPassword,
            nextPassword,
            access,
            refresh)
    for (secret in secrets.filter { it.isNotBlank() }.sortedByDescending { it.length }) {
      detail = detail.replace(secret, "[redacted]")
    }
    detail = Regex("\\b[0-9]{6}\\b").replace(detail, "[redacted]")
    detail = detail.replace(Regex("[\\p{Cntrl}\\s]+"), " ").trim().take(512)
    return "External SMTP did not accept the confirmation email " +
        "(Mailpit HTTP ${response.statusCode()}): $detail"
  }

  private fun validateEmail(message: JsonNode) {
    val text = message["Text"].asString()
    val lines = text.lines()
    val baseUrl =
        System.getenv("PUBLIC_BASE_URL")?.trim()?.takeIf { it.isNotEmpty() }?.trimEnd('/')
            ?: "http://localhost:$port"
    val endpoint =
        if (message["Subject"].asString() == "ModWeave: confirm sign-in") "/api/v1/auth/verify"
        else "/api/v1/auth/recovery/confirm"
    assertTrue(
        lines.any { Regex("[0-9]{6}").matches(it) }, "Email must show the code on its own line")
    assertTrue(
        lines.contains("POST $baseUrl$endpoint"),
        "Email must contain the absolute confirmation endpoint")
    assertFalse(text.contains("\\n"), "Email must use real line breaks")
  }

  private fun releasePendingMessages() {
    if (!CucumberApplication.mailConfiguration.enabled) return
    val inbox = mailbox("/api/v1/messages")
    val messages = inbox["messages"]
    val count = messages.count()
    assertEquals(inbox["total"].asInt(), count, "Mailpit must list every generated email")
    for (message in messages) {
      val messageId = message["ID"].asString()
      val detail = mailbox("/api/v1/message/$messageId")
      validateEmail(detail)
      assertTrue(
          detail["To"].any { it["Address"].asString() == email },
          "Test emails must target the configured recipient")
      release(messageId)
    }
    assertEquals(count, releasedMessages.size, "Every generated email must be accepted by SMTP")
  }

  private fun verify(id: String, value: String) =
      request("/auth/verify", mapOf("challengeId" to id, "code" to value))

  private fun recover(value: String) =
      request(
          "/auth/recovery/confirm",
          mapOf("challengeId" to recoveryChallenge, "code" to value, "newPassword" to nextPassword))

  private fun change(current: String, next: String) =
      request(
          "/auth/password/change",
          mapOf("currentPassword" to current, "newPassword" to next),
          access)

  @Допустим("зарегистрирован уникальный технический пользователь")
  fun register() {
    username = "lab05-${UUID.randomUUID().toString().take(20)}"
    email = CucumberApplication.mailConfiguration.recipient ?: "$username@example.test"
    password = System.getenv("LAB05_TEST_PASSWORD")?.takeIf { it.isNotBlank() } ?: randomSecret()
    originalPassword = password
    result =
        request(
            "/users",
            mapOf(
                "username" to username,
                "name" to "Lab05 technical user",
                "email" to email,
                "password" to password))
    status(200)
    assertEquals(username, payload()["username"].asString())
    passwordHashed()
  }

  @After
  fun cleanup(scenario: Scenario) {
    try {
      releasePendingMessages()
    } finally {
      if (CucumberApplication.mailConfiguration.enabled) {
        scenario.attach(
            "Accepted application emails: ${releasedMessages.size}", "text/plain", "SMTP delivery")
      }
      try {
        if (username.isNotBlank()) {
          jdbc.update("delete from modweave.users where username = ?", username)
          assertEquals(
              0,
              jdbc.queryForObject(
                  "select count(*) from modweave.users where username = ?",
                  Int::class.java,
                  username))
          assertEquals(
              0,
              jdbc.queryForObject(
                  "select count(*) from modweave.auth_accounts where username = ?",
                  Int::class.java,
                  username))
          assertEquals(
              0,
              jdbc.queryForObject(
                  "select count(*) from modweave.auth_challenges where username = ?",
                  Int::class.java,
                  username))
        }
      } finally {
        jdbc.update("delete from modweave.auth_protection_counters")
        jdbc.update("delete from modweave.auth_captchas")
        mailbox("/api/v1/messages", "DELETE")
      }
    }
  }

  @Когда("пользователь вводит правильный пароль")
  fun login() {
    result =
        request("/auth/login", mapOf("username" to username.uppercase(), "password" to password))
    if (result!!.statusCode() == 202) challenge = payload()["challengeId"].asString()
  }

  @Тогда("сервер запрашивает второй фактор без выдачи токенов")
  fun secondFactor() {
    status(202)
    assertFalse(payload().has("accessToken"))
    assertFalse(payload().has("refreshToken"))
    assertFalse(payload().has("code"))
    assertEquals("SECOND_FACTOR_REQUIRED", payload()["status"].asString())
    code(challenge)
  }

  @Тогда("без токена защищённая операция недоступна")
  fun anonymousDenied() {
    assertEquals(401, request("/auth/me", method = "GET").statusCode())
  }

  @Когда("пользователь подтверждает код из email")
  fun confirm() {
    result = verify(challenge, code(challenge))
    if (result!!.statusCode() == 200) {
      access = payload()["accessToken"].asString()
      refresh = payload()["refreshToken"].asString()
    }
  }

  @Тогда("выданы токены и доступна защищённая операция")
  fun authenticated() {
    status(200)
    assertTrue(access.isNotBlank())
    assertTrue(refresh.isNotBlank())
    val me = request("/auth/me", token = access, method = "GET")
    assertEquals(200, me.statusCode())
    assertEquals(username, json.readTree(me.body())["username"].asString())
    val renewed = request("/auth/refresh", mapOf("refreshToken" to refresh))
    assertEquals(200, renewed.statusCode())
    assertTrue(json.readTree(renewed.body())["accessToken"].asString().isNotBlank())
  }

  @Когда("пользователь входит с двумя факторами")
  fun fullLogin() {
    login()
    secondFactor()
    confirm()
    authenticated()
  }

  @Тогда("повторное использование кода отклонено")
  fun replay() {
    assertEquals(401, verify(challenge, code(challenge)).statusCode())
  }

  @Когда("выполнен вход с {word} паролем")
  fun invalidPassword(unused: String) {
    result = request("/auth/login", mapOf("username" to username, "password" to randomSecret()))
  }

  @Когда("выполнен вход с неизвестным пользователем")
  fun unknownUser() {
    result =
        request(
            "/auth/login",
            mapOf("username" to UUID.randomUUID().toString(), "password" to password))
  }

  @Тогда("запрос отклонён со статусом {int}")
  fun denied(expected: Int) {
    status(expected)
    assertFalse(payload().has("accessToken"))
    assertFalse(payload().has("refreshToken"))
  }

  @Тогда("письмо не отправлено")
  fun noEmail() {
    assertEquals(0, mailbox("/api/v1/messages")["total"].asInt())
  }

  @Когда("пользователь вводит неправильный код")
  fun incorrectCode() {
    result = verify(challenge, wrongCode)
  }

  @Когда("пароль введён неправильно три раза")
  fun threePasswords() {
    repeat(3) {
      invalidPassword("")
      if (it < 2) status(401)
    }
  }

  @Когда("пароль введён неправильно два раза")
  fun twoPasswords() {
    repeat(2) {
      invalidPassword("")
      status(401)
    }
  }

  @Когда("код введён неправильно три раза")
  fun threeCodes() {
    repeat(3) {
      incorrectCode()
      if (it < 2) status(401)
    }
  }

  @Когда("срок действия кода истёк")
  fun expireCode() {
    jdbc.update(
        "update modweave.auth_challenges set expires_at = current_timestamp - interval '1 second' where id = ?::uuid",
        recoveryChallenge.ifBlank { challenge })
  }

  @Когда("пользователь запрашивает новый код")
  fun resend() {
    previousChallenge = challenge
    login()
    secondFactor()
  }

  @Когда("пользователь подтверждает предыдущий код")
  fun oldCode() {
    result = verify(previousChallenge, code(previousChallenge))
  }

  @Тогда("предыдущий код принят")
  fun oldCodeAccepted() {
    status(200)
    assertTrue(payload().has("accessToken"))
  }

  @Когда("пользователь запрашивает восстановление")
  fun recovery() {
    result = request("/auth/recovery", mapOf("username" to username))
    status(202)
    recoveryChallenge = payload()["challengeId"].asString()
    recoveryCode = code(recoveryChallenge)
  }

  @Тогда("сервер подтверждает запрос без выдачи токенов")
  fun recoveryAccepted() {
    status(202)
    assertFalse(payload().has("code"))
    assertFalse(payload().has("accessToken"))
  }

  @Когда("пользователь восстанавливает доступ кодом из email и новым паролем")
  fun restore() {
    result = recover(recoveryCode)
    if (result!!.statusCode() == 204) password = nextPassword
  }

  @Тогда("новый пароль сохранён как BCrypt")
  fun recovered() {
    status(204)
    passwordHashed()
  }

  @Тогда("пароль сохранён как BCrypt")
  fun passwordHashed() {
    val hash =
        jdbc.queryForObject(
            "select password from modweave.users where username = ?",
            String::class.java,
            username)!!
    assertTrue(hash.startsWith("$" + "2"))
    assertTrue(encoder.matches(password, hash), "BCrypt must match the runtime password")
    assertTrue(hash != password, "Password must not be stored in plaintext")
  }

  @Тогда("прежние токены отклонены")
  fun revoked() {
    assertEquals(401, request("/auth/me", token = access, method = "GET").statusCode())
    assertEquals(401, request("/auth/refresh", mapOf("refreshToken" to refresh)).statusCode())
  }

  @Тогда("прежний пароль не позволяет войти")
  fun oldPassword() {
    assertEquals(
        401,
        request("/auth/login", mapOf("username" to username, "password" to originalPassword))
            .statusCode())
  }

  @Тогда("повторное восстановление тем же кодом отклонено")
  fun recoveryReplay() {
    assertEquals(401, recover(recoveryCode).statusCode())
  }

  @Когда("пользователь восстанавливает доступ неправильным кодом")
  fun incorrectRecovery() {
    result = recover(wrongCode)
  }

  @Когда("код восстановления введён неправильно три раза")
  fun recoveryLimit() {
    repeat(3) {
      incorrectRecovery()
      status(401)
    }
  }

  @Когда("неизвестный пользователь запрашивает восстановление")
  fun unknownRecovery() {
    result = request("/auth/recovery", mapOf("username" to UUID.randomUUID().toString()))
  }

  @Когда("пользователь меняет пароль с подтверждением текущего пароля")
  fun changePassword() {
    result = change(password, nextPassword)
    status(204)
    password = nextPassword
  }

  @Когда("пользователь меняет пароль с неправильным текущим паролем")
  fun wrongCurrent() {
    result = change(randomSecret(), nextPassword)
  }

  @Тогда("исходный пароль сохранён")
  fun unchanged() {
    assertTrue(
        encoder.matches(
            originalPassword,
            jdbc.queryForObject(
                "select password from modweave.users where username = ?",
                String::class.java,
                username)))
  }

  @Когда("пользователь меняет пароль на {string}")
  fun invalidNewQuoted(kind: String) = invalidNew(kind)

  @Когда("пользователь меняет пароль на короткий") fun shortNew() = invalidNew("короткий")

  @Когда("пользователь меняет пароль на текущий") fun sameNew() = invalidNew("текущий")

  @Когда("пользователь меняет пароль на длинный в UTF-8")
  fun longNew() = invalidNew("длинный в UTF-8")

  private fun invalidNew(kind: String) {
    result =
        change(
            password,
            when (kind) {
              "короткий" -> randomSecret().take(4)
              "текущий" -> password
              else -> "я".repeat(40)
            })
  }

  @Допустим("пароль установлен год назад")
  fun agedPassword() {
    jdbc.update(
        "insert into modweave.auth_accounts(username, password_changed_at) values (?, current_timestamp - interval '1 year') on conflict (username) do update set password_changed_at = excluded.password_changed_at",
        username)
  }

  @Когда("пользователь меняет пароль через профиль")
  fun profileBypass() {
    result = request("/users", mapOf("password" to nextPassword), access, "PATCH")
  }

  @Тогда("refresh-токен не даёт доступ к защищённой операции")
  fun refreshAsAccess() {
    assertEquals(401, request("/auth/me", token = refresh, method = "GET").statusCode())
  }

  @Тогда("access-токен нельзя использовать для обновления")
  fun accessAsRefresh() {
    assertEquals(401, request("/auth/refresh", mapOf("refreshToken" to access)).statusCode())
  }

  @Тогда("поддельный токен отклонён")
  fun forged() {
    assertEquals(401, request("/auth/me", token = access + "tampered", method = "GET").statusCode())
  }

  private fun parallel(action: () -> HttpResponse<String>) {
    Executors.newFixedThreadPool(3).use { executor ->
      concurrentStatuses =
          executor.invokeAll(List(3) { Callable { action().statusCode() } }).map { it.get() }
    }
  }

  @Когда("отправлены три параллельные попытки с неправильным паролем")
  fun concurrentPasswords() {
    parallel { request("/auth/login", mapOf("username" to username, "password" to randomSecret())) }
  }

  @Тогда("параллельные ошибки требуют капчу")
  fun concurrentCaptcha() {
    assertEquals(listOf(401, 401, 401), concurrentStatuses.sorted())
    login()
    captchaRequired()
  }

  @Когда("код подтверждён двумя параллельными запросами")
  fun concurrentCode() {
    val value = code(challenge)
    Executors.newFixedThreadPool(2).use { executor ->
      concurrentStatuses =
          executor.invokeAll(List(2) { Callable { verify(challenge, value).statusCode() } }).map {
            it.get()
          }
    }
  }

  @Тогда("только один запрос выдаёт токены")
  fun oneSuccess() {
    assertEquals(listOf(200, 401), concurrentStatuses.sorted())
  }

  @Тогда("требуется капча")
  fun captchaRequired() {
    status(403)
    assertEquals("CAPTCHA_REQUIRED", payload()["errorCode"].asString())
  }

  @Когда("пользователь получает капчу")
  fun prepareCaptcha() {
    result = request("/auth/captcha", mapOf("username" to username))
    status(200)
    assertFalse(payload().has("answer"))
    assertEquals(120, payload()["expiresInSeconds"].asInt())
    val data = payload()["imageDataUrl"].asString().removePrefix("data:image/png;base64,")
    val image = ImageIO.read(ByteArrayInputStream(Base64.getDecoder().decode(data)))
    assertEquals(240, image.width)
    assertEquals(90, image.height)
    captchaId = payload()["captchaId"].asString()
    captchaAnswer = randomSecret().take(6).uppercase()
    // Set a known human answer in the fixture; validation and consumption still use real HTTP.
    val hash =
        MessageDigest.getInstance("SHA-256")
            .digest("$captchaId:$captchaAnswer".toByteArray())
            .joinToString("") { "%02x".format(it) }
    jdbc.update(
        "update modweave.auth_captchas set answer_hash = ? where id = ?::uuid", hash, captchaId)
  }

  @Когда("пользователь отправляет ответ капчи")
  fun submitCaptcha() {
    result =
        request(
            "/auth/login",
            mapOf(
                "username" to username,
                "password" to password,
                "captchaId" to captchaId,
                "captchaAnswer" to captchaAnswer))
    if (result!!.statusCode() == 202) challenge = payload()["challengeId"].asString()
  }

  @Когда("пользователь проходит капчу")
  fun solveCaptcha() {
    prepareCaptcha()
    submitCaptcha()
    secondFactor()
  }

  @Когда("пользователь отправляет неправильный ответ капчи")
  fun wrongCaptcha() {
    result =
        request(
            "/auth/login",
            mapOf(
                "username" to username,
                "password" to password,
                "captchaId" to captchaId,
                "captchaAnswer" to "incorrect"))
  }

  @Когда("срок действия капчи истёк")
  fun expireCaptcha() {
    jdbc.update(
        "update modweave.auth_captchas set expires_at = current_timestamp - interval '1 second' where id = ?::uuid",
        captchaId)
  }

  @Когда("капча отправлена для другого логина")
  fun wrongCaptchaBinding() {
    result =
        request(
            "/auth/login",
            mapOf(
                "username" to UUID.randomUUID().toString(),
                "password" to password,
                "captchaId" to captchaId,
                "captchaAnswer" to captchaAnswer))
  }

  @Тогда("прежняя сессия и обновление токенов доступны")
  fun sessionPreserved() {
    assertEquals(200, request("/auth/me", token = access, method = "GET").statusCode())
    assertEquals(200, request("/auth/refresh", mapOf("refreshToken" to refresh)).statusCode())
  }

  @Когда("отправлены одиннадцать попыток входа")
  fun flood() {
    repeat(11) { invalidPassword("") }
  }

  @Тогда("сервер ограничивает частоту и сообщает время ожидания")
  fun rateLimited() {
    status(429)
    assertEquals("RATE_LIMITED", payload()["errorCode"].asString())
    val retry = result!!.headers().firstValue("Retry-After").orElseThrow().toLong()
    assertTrue(retry in 1..60)
    assertEquals(retry, payload()["retryAfterSeconds"].asLong())
  }

  @Когда("клиент подменяет IP заголовком")
  fun forgeSource() {
    result =
        request(
            "/auth/login",
            mapOf("username" to username, "password" to password),
            forwarded = "203.0.113.99")
  }

  @Когда("окно ограничения частоты истекло")
  fun expireRate() {
    jdbc.update(
        "update modweave.auth_protection_counters set expires_at = current_timestamp - interval '1 second'")
  }
}
