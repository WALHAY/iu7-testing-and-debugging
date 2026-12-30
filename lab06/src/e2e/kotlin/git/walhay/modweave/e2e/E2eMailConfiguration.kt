package git.walhay.modweave.e2e

internal class E2eMailConfiguration
private constructor(
    val recipient: String?,
    val sender: String?,
    val relayEnvironment: Map<String, String>,
) {
  val enabled: Boolean
    get() = recipient != null

  companion object {
    fun load(
        enabled: Boolean = java.lang.Boolean.getBoolean("lab05.email.enabled"),
        environment: Map<String, String> = System.getenv(),
    ): E2eMailConfiguration {
      if (!enabled) return E2eMailConfiguration(null, null, emptyMap())

      fun required(name: String): String =
          environment[name]?.takeIf { it.isNotBlank() }
              ?: error("Set $name before running BDD tests with email delivery")

      fun boolean(name: String, default: Boolean): Boolean =
          environment[name]?.takeIf { it.isNotBlank() }?.toBooleanStrictOrNull()
              ?: if (environment[name].isNullOrBlank()) default
              else error("$name must be true or false")

      fun email(name: String, value: String): String {
        val address = value.trim().lowercase()
        require(Regex("[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\\.[a-z]{2,}").matches(address)) {
          "$name must contain one email address"
        }
        return address
      }

      val recipient = email("LAB05_EMAIL_TO", required("LAB05_EMAIL_TO"))
      val host = required("SMTP_HOST").trim()
      require(host.none { it.isWhitespace() || it == '/' }) { "SMTP_HOST must be a hostname" }
      val ssl = boolean("SMTP_SSL", true)
      val starttls = boolean("SMTP_STARTTLS", false)
      val auth = boolean("SMTP_AUTH", true)
      require(!(ssl && starttls)) { "Enable either SMTP_SSL or SMTP_STARTTLS" }
      require(!auth || ssl || starttls) { "SMTP authentication requires SSL or STARTTLS" }
      val port =
          environment["SMTP_PORT"]?.let {
            it.toIntOrNull() ?: error("SMTP_PORT must be an integer")
          } ?: if (ssl) 465 else 587
      require(port in 1..65535) { "SMTP_PORT must be between 1 and 65535" }
      val username = if (auth) required("SMTP_USERNAME").trim() else ""
      val password = if (auth) required("SMTP_PASSWORD") else ""
      val sender =
          email(
              "SMTP_FROM",
              environment["SMTP_FROM"]?.takeIf { it.isNotBlank() }
                  ?: username.ifBlank {
                    error("Set SMTP_FROM before running BDD tests with email delivery")
                  })

      return E2eMailConfiguration(
          recipient,
          sender,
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
          ))
    }
  }
}
