package git.walhay.modweave.api.auth

import java.security.SecureRandom
import java.time.Instant
import java.util.UUID
import org.springframework.beans.factory.ObjectProvider
import org.springframework.cache.CacheManager
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.security.crypto.password.PasswordEncoder
import org.springframework.stereotype.Service
import org.springframework.transaction.annotation.Transactional

@Service
@Transactional(noRollbackFor = [AuthenticationFailure::class])
class JdbcAuthenticationService(
    private val jdbc: JdbcTemplate,
    private val encoder: PasswordEncoder,
    private val mail: AuthenticationMailSender,
    private val properties: AuthenticationProperties,
    private val cacheManager: ObjectProvider<CacheManager>,
    private val protection: AuthenticationProtection,
) : AuthenticationService {
  private val random = SecureRandom()
  private val dummyHash = encoder.encode(UUID.randomUUID().toString())!!

  override fun account(username: String): AuthAccount? = loadAccount(normalize(username), false)

  override fun captcha(
      username: String,
      purpose: String,
      attempt: AuthenticationAttempt
  ): AuthCaptcha = protection.captcha(normalize(username), attempt.source, purpose)

  override fun login(
      username: String,
      password: String,
      attempt: AuthenticationAttempt
  ): AuthChallenge {
    val normalized = normalize(username)
    protection.check(normalized, attempt, "LOGIN")
    val account = loadAccount(normalized, true)
    if (account == null) {
      encoder.matches(password, dummyHash)
      protection.recordFailure(normalized, attempt.source)
      fail(401, "Invalid credentials")
    }
    if (!encoder.matches(password, account.passwordHash)) {
      protection.recordFailure(normalized, attempt.source)
      fail(401, "Invalid credentials")
    }
    protection.reserveMail(normalized, attempt.source, "LOGIN")
    return issue(account, "LOGIN")
  }

  override fun verify(
      challengeId: UUID,
      code: String,
      attempt: AuthenticationAttempt
  ): AuthAccount {
    protection.checkCode(challengeId, attempt.source)
    val (account, challenge) = challenge(challengeId, "LOGIN")
    validateCode(challengeId, challenge, code)
    jdbc.update("delete from modweave.auth_challenges where id = ?", challengeId)
    return account
  }

  override fun requestRecovery(username: String, attempt: AuthenticationAttempt): AuthChallenge {
    val normalized = normalize(username)
    protection.check(normalized, attempt, "RECOVERY")
    protection.reserveMail(normalized, attempt.source, "RECOVERY")
    val account = loadAccount(normalized, true)
    // Uniform response shape: existence and delivery are never exposed to the caller.
    return if (account == null)
        AuthChallenge(UUID.randomUUID(), properties.codeTtl.seconds, "RECOVERY_REQUESTED")
    else issue(account, "RECOVERY")
  }

  override fun recover(
      challengeId: UUID,
      code: String,
      newPassword: String,
      attempt: AuthenticationAttempt
  ) {
    protection.checkCode(challengeId, attempt.source)
    val (account, challenge) = challenge(challengeId, "RECOVERY")
    validateCode(challengeId, challenge, code)
    validateNewPassword(newPassword, account.passwordHash)
    replacePassword(account, newPassword)
  }

  private fun validateCode(id: UUID, challenge: CodeChallenge, code: String) {
    if (challenge.attempts >= properties.maxAttempts) {
      throw AuthenticationFailure(
          401, "Code attempts exhausted; request a new code", "CODE_ATTEMPTS_EXHAUSTED")
    }
    if (!encoder.matches(code, challenge.hash)) {
      jdbc.update("update modweave.auth_challenges set attempts = attempts + 1 where id = ?", id)
      fail(401, "Invalid or expired code")
    }
  }

  override fun changePassword(
      username: String,
      tokenVersion: Long,
      currentPassword: String,
      newPassword: String,
      attempt: AuthenticationAttempt,
  ) {
    val normalized = normalize(username)
    protection.check(normalized, attempt, "CHANGE")
    val account = loadAccount(normalized, true) ?: fail(401, "Invalid credentials")
    if (account.tokenVersion != tokenVersion) fail(401, "Invalid session")
    if (!encoder.matches(currentPassword, account.passwordHash)) {
      protection.recordFailure(normalized, attempt.source)
      fail(401, "Invalid credentials")
    }
    validateNewPassword(newPassword, account.passwordHash)
    replacePassword(account, newPassword)
  }

  private fun validateNewPassword(password: String, hash: String) {
    if (password.length < 8 || password.toByteArray(Charsets.UTF_8).size > 72)
        fail(400, "Password must contain at least 8 characters and at most 72 UTF-8 bytes")
    if (encoder.matches(password, hash))
        fail(400, "New password must differ from the current password")
  }

  private fun replacePassword(account: AuthAccount, password: String) {
    jdbc.update(
        "update modweave.users set password = ? where username = ?",
        encoder.encode(password),
        account.username)
    jdbc.update(
        "update modweave.auth_accounts set password_changed_at = current_timestamp, token_version = token_version + 1 where username = ?",
        account.username)
    jdbc.update("delete from modweave.auth_challenges where username = ?", account.username)
    cacheManager.ifAvailable?.getCache("users")?.clear()
  }

  private fun loadAccount(username: String, lock: Boolean): AuthAccount? {
    jdbc.update(
        "insert into modweave.auth_accounts(username, password_changed_at) select username, register_date at time zone 'UTC' from modweave.users where username = ? on conflict (username) do nothing",
        username)
    if (lock)
        jdbc.query(
            "select username from modweave.auth_accounts where username = ? for update",
            { rs, _ -> rs.getString(1) },
            username)
    // Read the password in a fresh statement after acquiring the lock, so a concurrent
    // password replacement cannot leave an old hash paired with the new token version.
    return jdbc
        .query(
            "select u.username, u.password, u.email, u.is_admin, a.password_changed_at, a.token_version from modweave.users u join modweave.auth_accounts a using (username) where u.username = ?",
            { rs, _ ->
              val changed = rs.getTimestamp("password_changed_at").toInstant()
              AuthAccount(
                  rs.getString("username"),
                  rs.getString("password"),
                  rs.getString("email"),
                  rs.getBoolean("is_admin"),
                  changed,
                  rs.getLong("token_version"))
            },
            username)
        .firstOrNull()
  }

  private data class CodeChallenge(val hash: String, val attempts: Int)

  private fun challenge(id: UUID, purpose: String): Pair<AuthAccount, CodeChallenge> {
    val username =
        jdbc
            .query(
                "select username from modweave.auth_challenges where id = ? and purpose = ?",
                { rs, _ -> rs.getString(1) },
                id,
                purpose)
            .firstOrNull() ?: fail(401, "Invalid or expired code")
    // Always lock the account before its challenge, including concurrent consumption and recovery.
    val account = loadAccount(username, true) ?: fail(401, "Invalid or expired code")
    val challenge =
        jdbc
            .query(
                "select code_hash, attempts from modweave.auth_challenges where id = ? and purpose = ? and expires_at > current_timestamp for update",
                { rs, _ -> CodeChallenge(rs.getString(1), rs.getInt(2)) },
                id,
                purpose)
            .firstOrNull() ?: fail(401, "Invalid or expired code")
    return account to challenge
  }

  private fun issue(account: AuthAccount, purpose: String): AuthChallenge {
    val id = UUID.randomUUID()
    val code = random.nextInt(1_000_000).toString().padStart(6, '0')
    jdbc.update(
        "insert into modweave.auth_challenges(id, username, purpose, code_hash, expires_at) values (?, ?, ?, ?, ?)",
        id,
        account.username,
        purpose,
        encoder.encode(code),
        java.sql.Timestamp.from(Instant.now().plus(properties.codeTtl)))
    mail.send(account.email, purpose, id, code)
    return AuthChallenge(
        id,
        properties.codeTtl.seconds,
        if (purpose == "LOGIN") "SECOND_FACTOR_REQUIRED" else "RECOVERY_REQUESTED")
  }

  private fun normalize(username: String): String = username.trim().lowercase()

  private fun fail(status: Int, reason: String): Nothing =
      throw AuthenticationFailure(status, reason)
}
