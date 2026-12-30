package git.walhay.modweave.e2e

internal class E2eMailConfiguration
private constructor(
    val recipient: String?,
    val sender: String?,
    val relayEnvironment: Map<String, String>,
) {
  val enabled: Boolean = recipient != null

  companion object {
    fun load(
        enabled: Boolean = java.lang.Boolean.getBoolean("lab05.email.enabled"),
        environment: Map<String, String> = System.getenv(),
    ): E2eMailConfiguration {
      if (!enabled) return E2eMailConfiguration(null, null, emptyMap())

      val mail = MailEnvironment(environment)
      val recipient = mail.email("LAB05_EMAIL_TO", mail.required("LAB05_EMAIL_TO"))
      val relay = mail.relaySettings()
      val sender = mail.sender(relay.username)
      return E2eMailConfiguration(recipient, sender, relay.environment(recipient, sender))
    }
  }

  private class MailEnvironment(private val values: Map<String, String>) {
    fun required(name: String): String =
        values[name]?.takeIf { it.isNotBlank() }
            ?: error("Set $name before running BDD tests with email delivery")

    private fun boolean(name: String, default: Boolean): Boolean {
      val value = values[name]?.takeIf { it.isNotBlank() } ?: return default
      return value.toBooleanStrictOrNull() ?: error("$name must be true or false")
    }

    fun email(name: String, value: String): String {
      val address = value.trim().lowercase()
      require(Regex("[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\\.[a-z]{2,}").matches(address)) {
        "$name must contain one email address"
      }
      return address
    }

    private fun port(ssl: Boolean): Int {
      val value = values["SMTP_PORT"] ?: return if (ssl) 465 else 587
      val port = value.toIntOrNull() ?: error("SMTP_PORT must be an integer")
      require(port in 1..65535) { "SMTP_PORT must be between 1 and 65535" }
      return port
    }

    fun relaySettings(): RelaySettings {
      val host = required("SMTP_HOST").trim()
      require(host.none { it.isWhitespace() || it == '/' }) { "SMTP_HOST must be a hostname" }
      val ssl = boolean("SMTP_SSL", true)
      val starttls = boolean("SMTP_STARTTLS", false)
      val auth = boolean("SMTP_AUTH", true)
      require(!(ssl && starttls)) { "Enable either SMTP_SSL or SMTP_STARTTLS" }
      require(!auth || ssl || starttls) { "SMTP authentication requires SSL or STARTTLS" }
      val port = port(ssl)
      val username = if (auth) required("SMTP_USERNAME").trim() else ""
      val password = if (auth) required("SMTP_PASSWORD") else ""
      return RelaySettings(host, port, ssl, starttls, auth, username, password)
    }

    fun sender(username: String): String =
        email(
            "SMTP_FROM",
            values["SMTP_FROM"]?.takeIf { it.isNotBlank() }
                ?: username.ifBlank {
                  error("Set SMTP_FROM before running BDD tests with email delivery")
                })
  }

  private data class RelaySettings(
      val host: String,
      val port: Int,
      val ssl: Boolean,
      val starttls: Boolean,
      val auth: Boolean,
      val username: String,
      val password: String,
  ) {
    fun environment(recipient: String, sender: String): Map<String, String> =
        mapOf(
            "MP_SMTP_RELAY_HOST" to host,
            "MP_SMTP_RELAY_PORT" to port.toString(),
            "MP_SMTP_RELAY_TLS" to ssl.toString(),
            "MP_SMTP_RELAY_STARTTLS" to starttls.toString(),
            "MP_SMTP_RELAY_AUTH" to if (auth) "login" else "none",
            "MP_SMTP_RELAY_USERNAME" to username,
            "MP_SMTP_RELAY_PASSWORD" to password,
            "MP_SMTP_RELAY_OVERRIDE_FROM" to sender,
            "MP_SMTP_RELAY_RETURN_PATH" to sender,
            "MP_SMTP_RELAY_ALLOWED_RECIPIENTS" to "^${Regex.escape(recipient)}$",
        )
  }
}
