package git.walhay.modweave.api.auth

import java.awt.Color
import java.awt.Font
import java.awt.RenderingHints
import java.awt.image.BufferedImage
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.security.SecureRandom
import java.time.Duration
import java.util.Base64
import java.util.UUID
import javax.imageio.ImageIO
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.scheduling.annotation.Scheduled
import org.springframework.stereotype.Service
import org.springframework.transaction.annotation.Transactional

@Service
@Transactional(noRollbackFor = [AuthenticationFailure::class])
class JdbcAuthenticationProtection(
    private val jdbc: JdbcTemplate,
    private val properties: AuthenticationProperties,
) : AuthenticationProtection {
  private val random = SecureRandom()

  override fun check(username: String, attempt: AuthenticationAttempt, purpose: String) {
    require(purpose in setOf("LOGIN", "RECOVERY", "CHANGE"))
    sourceLimit(attempt.source)
    limit("request:$purpose:${attempt.source}:$username", properties.loginRequestLimit)
    val required =
        risk("risk:source:${attempt.source}") >= properties.maxAttempts ||
            risk("risk:account:$username") >= properties.maxAttempts
    if (required || attempt.captchaId != null || attempt.captchaAnswer != null) {
      val id = attempt.captchaId ?: captchaRequired()
      val answer = attempt.captchaAnswer ?: captchaRequired()
      // DELETE with the binding is atomic. A different client cannot consume this CAPTCHA.
      val hashes =
          jdbc.query(
              "delete from modweave.auth_captchas where id = ? and binding_hash = ? and expires_at > current_timestamp returning answer_hash",
              { rs, _ -> rs.getString(1) },
              id,
              digest("$purpose:${attempt.source}:$username"),
          )
      if (hashes.size != 1 ||
          !MessageDigest.isEqual(
              hashes[0].toByteArray(), digest("$id:${answer.trim().uppercase()}").toByteArray())) {
        captchaRequired()
      }
    }
  }

  override fun recordFailure(username: String, source: String) {
    increment("risk:source:$source", properties.riskWindow)
    increment("risk:account:$username", properties.riskWindow)
  }

  override fun checkCode(challengeId: UUID, source: String) {
    sourceLimit(source)
    limit("code:$source:$challengeId", properties.loginRequestLimit)
  }

  override fun reserveMail(username: String, source: String, purpose: String) {
    limit("mail:$purpose:source:$source", properties.mailRequestLimit)
    limit("mail:$purpose:account:$username", properties.mailRequestLimit)
  }

  override fun captcha(username: String, source: String, purpose: String): AuthCaptcha {
    require(purpose in setOf("LOGIN", "RECOVERY", "CHANGE"))
    sourceLimit(source)
    limit("captcha:$source", properties.loginRequestLimit)
    val id = UUID.randomUUID()
    val alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    val answer = (1..6).map { alphabet[random.nextInt(alphabet.length)] }.joinToString("")
    jdbc.update(
        "insert into modweave.auth_captchas(id, answer_hash, binding_hash, expires_at) values (?, ?, ?, current_timestamp + (? * interval '1 second'))",
        id,
        digest("$id:$answer"),
        digest("$purpose:$source:$username"),
        properties.captchaTtl.seconds,
    )
    cleanup()
    return AuthCaptcha(id, render(answer), properties.captchaTtl.seconds)
  }

  @Scheduled(fixedDelay = 60000)
  fun cleanup() {
    jdbc.update("delete from modweave.auth_challenges where expires_at <= current_timestamp")
    jdbc.update("delete from modweave.auth_captchas where expires_at <= current_timestamp")
    jdbc.update(
        "delete from modweave.auth_protection_counters where expires_at <= current_timestamp")
  }

  private fun sourceLimit(source: String) =
      limit("request:source:$source", properties.sourceRequestLimit)

  private fun limit(key: String, maximum: Int) {
    val (value, retry) = increment(key, properties.rateWindow)
    if (value > maximum) {
      throw AuthenticationFailure(
          429, "Too many attempts; try again later", "RATE_LIMITED", retry.coerceAtLeast(1))
    }
  }

  private fun risk(key: String): Int =
      jdbc
          .query(
              "select value from modweave.auth_protection_counters where counter_key = ? and expires_at > current_timestamp",
              { rs, _ -> rs.getInt(1) },
              digest(key),
          )
          .firstOrNull() ?: 0

  private fun increment(key: String, ttl: Duration): Pair<Int, Long> =
      jdbc.queryForObject(
          """
          insert into modweave.auth_protection_counters(counter_key, value, expires_at)
          values (?, 1, current_timestamp + (? * interval '1 second'))
          on conflict (counter_key) do update set
            value = case when auth_protection_counters.expires_at <= current_timestamp
                         then 1 else least(auth_protection_counters.value + 1, 1000000) end,
            expires_at = case when auth_protection_counters.expires_at <= current_timestamp
                              then excluded.expires_at else auth_protection_counters.expires_at end
          returning value, ceil(extract(epoch from (expires_at - current_timestamp))) as retry
          """
              .trimIndent(),
          { rs, _ -> rs.getInt("value") to rs.getLong("retry") },
          digest(key),
          ttl.seconds,
      )

  private fun captchaRequired(): Nothing =
      throw AuthenticationFailure(403, "Complete a new CAPTCHA to continue", "CAPTCHA_REQUIRED")

  private fun render(answer: String): String {
    val image = BufferedImage(240, 90, BufferedImage.TYPE_INT_RGB)
    val graphics = image.createGraphics()
    try {
      graphics.color = Color(246, 247, 242)
      graphics.fillRect(0, 0, image.width, image.height)
      graphics.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON)
      repeat(14) {
        graphics.color = Color(175 + random.nextInt(60), 180 + random.nextInt(50), 180)
        graphics.drawLine(
            random.nextInt(240), random.nextInt(90), random.nextInt(240), random.nextInt(90))
      }
      graphics.font = Font(Font.SANS_SERIF, Font.BOLD, 32)
      answer.forEachIndexed { index, char ->
        graphics.color = Color(30 + random.nextInt(40), 40 + random.nextInt(40), 60)
        graphics.drawString(char.toString(), 16 + index * 36, 53 + random.nextInt(12))
      }
    } finally {
      graphics.dispose()
    }
    val bytes = ByteArrayOutputStream()
    check(ImageIO.write(image, "png", bytes))
    return "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes.toByteArray())
  }

  companion object {
    internal fun digest(value: String): String =
        MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8)).joinToString(
            "") {
              "%02x".format(it)
            }
  }
}
