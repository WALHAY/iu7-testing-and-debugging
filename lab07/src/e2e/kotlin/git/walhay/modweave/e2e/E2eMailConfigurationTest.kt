package git.walhay.modweave.e2e

import org.junit.jupiter.api.Assertions.*
import org.junit.jupiter.api.Test

class E2eMailConfigurationTest {
  private val environment =
      mapOf(
          "LAB05_EMAIL_TO" to " Student@example.com ",
          "SMTP_HOST" to " smtp.example.com ",
          "SMTP_USERNAME" to " Sender@example.com ",
          "SMTP_PASSWORD" to " relay password ",
      )

  @Test
  fun `disabled relay does not require SMTP settings`() {
    val mail = E2eMailConfiguration.load(false, emptyMap())
    assertFalse(mail.enabled)
    assertNull(mail.recipient)
    assertNull(mail.sender)
    assertTrue(mail.relayEnvironment.isEmpty())
  }

  @Test
  fun `defaults use authenticated SSL and restrict the normalized recipient`() {
    val mail = E2eMailConfiguration.load(true, environment)
    assertTrue(mail.enabled)
    assertEquals("student@example.com", mail.recipient)
    assertEquals("sender@example.com", mail.sender)
    assertEquals("smtp.example.com", mail.relayEnvironment["MP_SMTP_RELAY_HOST"])
    assertEquals("465", mail.relayEnvironment["MP_SMTP_RELAY_PORT"])
    assertEquals("true", mail.relayEnvironment["MP_SMTP_RELAY_TLS"])
    assertEquals("false", mail.relayEnvironment["MP_SMTP_RELAY_STARTTLS"])
    assertEquals("login", mail.relayEnvironment["MP_SMTP_RELAY_AUTH"])
    val allowed = Regex(mail.relayEnvironment.getValue("MP_SMTP_RELAY_ALLOWED_RECIPIENTS"))
    assertTrue(allowed.matches("student@example.com"))
    assertFalse(allowed.matches("other@example.com"))
    assertFalse(allowed.matches("prefix-student@example.com"))
  }

  @Test
  fun `STARTTLS defaults to port 587 and preserves the password verbatim`() {
    val mail =
        E2eMailConfiguration.load(
            true, environment + mapOf("SMTP_SSL" to "false", "SMTP_STARTTLS" to "true"))
    assertEquals("587", mail.relayEnvironment["MP_SMTP_RELAY_PORT"])
    assertEquals("false", mail.relayEnvironment["MP_SMTP_RELAY_TLS"])
    assertEquals("true", mail.relayEnvironment["MP_SMTP_RELAY_STARTTLS"])
    assertEquals("Sender@example.com", mail.relayEnvironment["MP_SMTP_RELAY_USERNAME"])
    assertEquals(" relay password ", mail.relayEnvironment["MP_SMTP_RELAY_PASSWORD"])
  }

  @Test
  fun `unauthenticated relay accepts an explicit sender without credentials`() {
    val values =
        environment - setOf("SMTP_USERNAME", "SMTP_PASSWORD") +
            mapOf("SMTP_SSL" to "false", "SMTP_AUTH" to "false", "SMTP_FROM" to "robot@example.com")
    val mail = E2eMailConfiguration.load(true, values)
    assertEquals("robot@example.com", mail.sender)
    assertEquals("none", mail.relayEnvironment["MP_SMTP_RELAY_AUTH"])
    assertEquals("", mail.relayEnvironment["MP_SMTP_RELAY_USERNAME"])
    assertEquals("", mail.relayEnvironment["MP_SMTP_RELAY_PASSWORD"])
  }

  @Test
  fun `unsafe authentication and simultaneous TLS modes are rejected`() {
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(
          true, environment + mapOf("SMTP_SSL" to "false", "SMTP_AUTH" to "true"))
    }
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_STARTTLS" to "true"))
    }
  }

  @Test
  fun `boolean flags remain strict and blank flags use their defaults`() {
    assertThrows(IllegalStateException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_SSL" to " True "))
    }
    val mail = E2eMailConfiguration.load(true, environment + ("SMTP_SSL" to "   "))
    assertEquals("true", mail.relayEnvironment["MP_SMTP_RELAY_TLS"])
  }

  @Test
  fun `port errors and boundary values are checked`() {
    assertThrows(IllegalStateException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_PORT" to ""))
    }
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_PORT" to "0"))
    }
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_PORT" to "65536"))
    }
    val mail = E2eMailConfiguration.load(true, environment + ("SMTP_PORT" to "2525"))
    assertEquals("2525", mail.relayEnvironment["MP_SMTP_RELAY_PORT"])
  }

  @Test
  fun `missing credentials invalid host and multiple recipients are rejected`() {
    assertThrows(IllegalStateException::class.java) {
      E2eMailConfiguration.load(true, environment - "SMTP_PASSWORD")
    }
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(true, environment + ("SMTP_HOST" to "smtp.example.com/path"))
    }
    assertThrows(IllegalArgumentException::class.java) {
      E2eMailConfiguration.load(
          true, environment + ("LAB05_EMAIL_TO" to "a@example.com,b@example.com"))
    }
  }
}
