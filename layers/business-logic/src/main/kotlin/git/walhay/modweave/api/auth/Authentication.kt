package git.walhay.modweave.api.auth

import java.net.URI
import java.net.URISyntaxException
import java.time.Duration
import java.time.Instant
import java.util.UUID
import org.springframework.boot.context.properties.ConfigurationProperties

@ConfigurationProperties("security.authentication")
data class AuthenticationProperties(
    val maxAttempts: Int = 3,
    val codeTtl: Duration = Duration.ofMinutes(5),
    val mailFrom: String = "security@modweave.example",
    val publicBaseUrl: String? = null,
    val riskWindow: Duration = Duration.ofMinutes(15),
    val rateWindow: Duration = Duration.ofMinutes(1),
    val sourceRequestLimit: Int = 60,
    val loginRequestLimit: Int = 10,
    val mailRequestLimit: Int = 3,
    val captchaTtl: Duration = Duration.ofMinutes(2),
) {
  init {
    require(maxAttempts > 0)
    require(!codeTtl.isNegative && !codeTtl.isZero)
    require(sourceRequestLimit > 0 && loginRequestLimit > 0 && mailRequestLimit > 0)
    for (duration in listOf(riskWindow, rateWindow, captchaTtl)) {
      require(duration.seconds > 0)
    }
    if (!publicBaseUrl.isNullOrBlank()) {
      val uri =
          try {
            URI(publicBaseUrl.trim())
          } catch (_: URISyntaxException) {
            throw IllegalArgumentException("PUBLIC_BASE_URL must be a valid HTTP(S) base URL")
          }
      require(
          uri.scheme?.lowercase() in listOf("http", "https") &&
              !uri.host.isNullOrBlank() &&
              uri.rawUserInfo == null &&
              uri.rawQuery == null &&
              uri.rawFragment == null) {
            "PUBLIC_BASE_URL must be an absolute HTTP(S) URL without credentials, query or fragment"
          }
    }
  }
}

data class AuthAccount(
    val username: String,
    val passwordHash: String,
    val email: String,
    val admin: Boolean,
    val passwordChangedAt: Instant,
    val tokenVersion: Long,
)

data class AuthChallenge(val challengeId: UUID, val expiresInSeconds: Long, val status: String)

data class AuthenticationAttempt(
    val source: String,
    val captchaId: UUID? = null,
    val captchaAnswer: String? = null,
)

data class AuthCaptcha(
    val captchaId: UUID,
    val imageDataUrl: String,
    val expiresInSeconds: Long,
)

class AuthenticationFailure(
    val status: Int,
    val reason: String,
    val errorCode: String = "AUTHENTICATION_FAILED",
    val retryAfterSeconds: Long? = null,
) : RuntimeException(reason)

interface AuthenticationProtection {
  fun check(username: String, attempt: AuthenticationAttempt, purpose: String)

  fun recordFailure(username: String, source: String)

  fun checkCode(challengeId: UUID, source: String)

  fun reserveMail(username: String, source: String, purpose: String)

  fun captcha(username: String, source: String, purpose: String): AuthCaptcha
}

interface AuthenticationService {
  fun account(username: String): AuthAccount?

  fun captcha(username: String, purpose: String, attempt: AuthenticationAttempt): AuthCaptcha

  fun login(username: String, password: String, attempt: AuthenticationAttempt): AuthChallenge

  fun verify(challengeId: UUID, code: String, attempt: AuthenticationAttempt): AuthAccount

  fun requestRecovery(username: String, attempt: AuthenticationAttempt): AuthChallenge

  fun recover(challengeId: UUID, code: String, newPassword: String, attempt: AuthenticationAttempt)

  fun changePassword(
      username: String,
      tokenVersion: Long,
      currentPassword: String,
      newPassword: String,
      attempt: AuthenticationAttempt,
  )
}

interface AuthenticationMailSender {
  fun send(email: String, purpose: String, challengeId: UUID, code: String)
}
