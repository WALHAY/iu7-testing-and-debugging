package git.walhay.modweave.e2e

import git.walhay.modweave.ModweaveApplication
import io.cucumber.spring.CucumberContextConfiguration
import java.security.SecureRandom
import java.util.Base64
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.testcontainers.DockerClientFactory
import org.testcontainers.containers.GenericContainer
import org.testcontainers.postgresql.PostgreSQLContainer
import org.testcontainers.utility.MountableFile

internal fun randomSecret(): String =
    Base64.getUrlEncoder()
        .withoutPadding()
        .encodeToString(ByteArray(32).also { SecureRandom().nextBytes(it) })

@CucumberContextConfiguration
@SpringBootTest(
    classes = [ModweaveApplication::class],
    webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class CucumberApplication {
  companion object {
    init {
      System.getenv("LAB02_STAGE_DIR")?.let {
        java.nio.file.Files.writeString(
            java.nio.file.Path.of(it, "testcontainers-session"), DockerClientFactory.SESSION_ID)
      }
    }

    internal val mailConfiguration = E2eMailConfiguration.load()

    private val postgres by lazy {
      PostgreSQLContainer("postgres:16-alpine").apply {
        withPassword(randomSecret())
        for ((index, script) in
            listOf(
                    "init.sql",
                    "storage-cleanup.sql",
                    "authentication.sql",
                    "lab08-modrinth-tags.sql")
                .withIndex()) {
          withCopyFileToContainer(
              MountableFile.forClasspathResource(script),
              "/docker-entrypoint-initdb.d/0${index + 1}-$script")
        }
        start()
      }
    }
    private val redis by lazy {
      GenericContainer("redis:7-alpine").withExposedPorts(6379).apply { start() }
    }
    private val mail by lazy {
      GenericContainer("axllent/mailpit:v1.27.8")
          .withExposedPorts(1025, 8025)
          .withEnv(mailConfiguration.relayEnvironment)
          .apply { start() }
    }
    private val s3 by lazy {
      GenericContainer(
              "chrislusf/seaweedfs@sha256:4e61d15fd35994cb1e43e1e553dff106794841fd9a99ade2fc8c8bfce4d7872d")
          .withExposedPorts(8333)
          .withCommand("server", "-dir=/data", "-s3", "-s3.port=8333", "-ip.bind=0.0.0.0")
          .apply { start() }
    }
    val mailboxUrl: String
      get() = "http://${mail.host}:${mail.getMappedPort(8025)}"

    @JvmStatic
    @DynamicPropertySource
    fun properties(registry: DynamicPropertyRegistry) {
      registry.add("spring.datasource.url") { postgres.jdbcUrl }
      registry.add("spring.datasource.username") { postgres.username }
      registry.add("spring.datasource.password") { postgres.password }
      registry.add("spring.data.redis.host") { redis.host }
      registry.add("spring.data.redis.port") { redis.getMappedPort(6379) }
      registry.add("spring.mail.host") { mail.host }
      registry.add("spring.mail.port") { mail.getMappedPort(1025) }
      registry.add("spring.mail.username") { "" }
      registry.add("spring.mail.password") { "" }
      registry.add("spring.mail.properties.mail.smtp.auth") { "false" }
      registry.add("spring.mail.properties.mail.smtp.starttls.enable") { "false" }
      registry.add("spring.mail.properties.mail.smtp.ssl.enable") { "false" }
      registry.add("security.authentication.mail-from") {
        mailConfiguration.sender ?: "security@modweave.example"
      }
      val jwtSecret =
          Base64.getEncoder().encodeToString(ByteArray(48).also { SecureRandom().nextBytes(it) })
      registry.add("security.jwt.secret") { jwtSecret }
      registry.add("storage.s3.username") { randomSecret() }
      registry.add("storage.s3.password") { randomSecret() }
      registry.add("storage.s3.endpoint") { "http://${s3.host}:${s3.getMappedPort(8333)}" }
      registry.add("logging.level.git.walhay.modweave") { "WARN" }
      registry.add("logging.level.org.springframework") { "WARN" }
      registry.add("storage.cleanup.poll-interval-ms") { "60000" }
    }
  }
}
