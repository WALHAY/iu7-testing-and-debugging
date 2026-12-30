package git.walhay.modweave.api.auth

import java.util.UUID
import org.springframework.core.env.Environment
import org.springframework.mail.SimpleMailMessage
import org.springframework.mail.javamail.JavaMailSender
import org.springframework.stereotype.Component

@Component
class SmtpAuthenticationMailSender(
    private val sender: JavaMailSender,
    private val properties: AuthenticationProperties,
    private val environment: Environment,
) : AuthenticationMailSender {
  override fun send(email: String, purpose: String, challengeId: UUID, code: String) {
    val login = purpose == "LOGIN"
    val endpoint = if (login) "/api/v1/auth/verify" else "/api/v1/auth/recovery/confirm"
    val confirmationUrl = baseUrl() + endpoint
    sender.send(
        SimpleMailMessage().apply {
          setFrom(properties.mailFrom)
          setTo(email)
          subject =
              if (purpose == "LOGIN") "ModWeave: confirm sign-in" else "ModWeave: recover account"
          text =
              """
              ${if (login) "Код подтверждения входа в ModWeave:" else "Код восстановления доступа к ModWeave:"}

              $code

              Код действует ${properties.codeTtl.toMinutes()} минут.

              Адрес подтверждения (метод POST):
              POST $confirmationUrl

              Параметры запроса:
              challengeId=$challengeId
              code=$code
              ${if (login) "" else "Для восстановления передайте новый пароль в поле newPassword."}
              """
                  .trimIndent()
                  .trimEnd() + "\n"
        })
  }

  private fun baseUrl(): String =
      properties.publicBaseUrl?.trim()?.takeIf { it.isNotEmpty() }?.trimEnd('/')
          ?: run {
            val port =
                environment.getProperty("local.server.port")
                    ?: environment.getProperty("server.port", "8080")
            val contextPath =
                environment.getProperty("server.servlet.context-path", "").trimEnd('/')
            "http://localhost:$port$contextPath"
          }
}
