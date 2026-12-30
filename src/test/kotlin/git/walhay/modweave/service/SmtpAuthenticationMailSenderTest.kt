package git.walhay.modweave.service

import git.walhay.modweave.api.auth.AuthenticationProperties
import git.walhay.modweave.api.auth.SmtpAuthenticationMailSender
import git.walhay.modweave.testutils.InteractionTest
import java.util.UUID
import org.junit.jupiter.api.Assertions.*
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import org.mockito.kotlin.argumentCaptor
import org.mockito.kotlin.mock
import org.mockito.kotlin.verify
import org.springframework.mail.SimpleMailMessage
import org.springframework.mail.javamail.JavaMailSender
import org.springframework.mock.env.MockEnvironment

@InteractionTest
class SmtpAuthenticationMailSenderTest {
  private val challengeId = UUID.randomUUID()

  private fun message(
      purpose: String = "LOGIN",
      publicBaseUrl: String? = null,
      environment: MockEnvironment = MockEnvironment(),
  ): SimpleMailMessage {
    val smtp = mock<JavaMailSender>()
    SmtpAuthenticationMailSender(
            smtp,
            AuthenticationProperties(
                mailFrom = "security@modweave.example", publicBaseUrl = publicBaseUrl),
            environment)
        .send("recipient@example.test", purpose, challengeId, "123456")
    val capture = argumentCaptor<SimpleMailMessage>()
    verify(smtp).send(capture.capture())
    return capture.firstValue
  }

  @Test
  fun `login email has a readable code and absolute endpoint with deployment prefix`() {
    val email = message(publicBaseUrl = "https://modweave.example/app/")
    val lines = email.text!!.lines()
    assertEquals("security@modweave.example", email.from)
    assertEquals(listOf("recipient@example.test"), email.to!!.toList())
    assertTrue(lines.contains("123456"))
    assertTrue(lines.contains("POST https://modweave.example/app/api/v1/auth/verify"))
    assertTrue(lines.contains("challengeId=$challengeId"))
    assertTrue(lines.contains("code=123456"))
    assertFalse(email.text!!.contains("\\n"))
  }

  @Test
  fun `recovery email targets recovery confirmation and describes the new password field`() {
    val email = message(purpose = "RECOVERY", publicBaseUrl = "https://modweave.example")
    assertTrue(
        email.text!!.lines().contains("POST https://modweave.example/api/v1/auth/recovery/confirm"))
    assertTrue(email.text!!.lines().contains("123456"))
    assertTrue(email.text!!.contains("newPassword"))
  }

  @Test
  fun `local email uses the actual running port and servlet context path`() {
    val email =
        message(
            environment =
                MockEnvironment()
                    .withProperty("server.port", "8080")
                    .withProperty("local.server.port", "35678")
                    .withProperty("server.servlet.context-path", "/modweave"))
    assertTrue(
        email.text!!.lines().contains("POST http://localhost:35678/modweave/api/v1/auth/verify"))
  }

  @Test
  fun `local email defaults to the development server address`() {
    assertTrue(message().text!!.lines().contains("POST http://localhost:8080/api/v1/auth/verify"))
  }

  @ParameterizedTest
  @ValueSource(
      strings =
          [
              "/auth/verify",
              "ftp://modweave.example",
              "https://user:password@modweave.example",
              "https://modweave.example?code=123456",
              "https://modweave.example#verify",
              "https://modweave.example/invalid%path",
          ])
  fun `public base URL rejects relative addresses and unsafe URL components`(url: String) {
    assertThrows(IllegalArgumentException::class.java) {
      AuthenticationProperties(publicBaseUrl = url)
    }
  }
}
