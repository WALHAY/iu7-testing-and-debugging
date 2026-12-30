package lab03

import com.zaxxer.hikari.HikariDataSource
import git.walhay.modweave.api.file.FileId
import git.walhay.modweave.api.file.repository.JpaFileRepository
import git.walhay.modweave.api.mod.Mod
import git.walhay.modweave.api.mod.ModId
import git.walhay.modweave.api.mod.repository.JpaModRepository
import git.walhay.modweave.api.version.VersionStatus
import java.util.UUID
import javax.sql.DataSource
import org.hibernate.SessionFactory
import org.springframework.context.annotation.AnnotationConfigApplicationContext
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.context.annotation.Import
import org.springframework.core.io.ClassPathResource
import org.springframework.data.domain.PageRequest
import org.springframework.data.domain.Sort
import org.springframework.data.jpa.repository.config.EnableJpaRepositories
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.jdbc.datasource.DataSourceTransactionManager
import org.springframework.jdbc.datasource.init.ScriptUtils
import org.springframework.orm.jpa.JpaTransactionManager
import org.springframework.orm.jpa.LocalContainerEntityManagerFactoryBean
import org.springframework.orm.jpa.vendor.HibernateJpaVendorAdapter
import org.springframework.transaction.annotation.EnableTransactionManagement
import org.springframework.transaction.support.TransactionTemplate

/** Uses the production schema, entities, Spring Data queries and repository adapters. */
class DatabaseFixture(size: Int, pageSize: Int) : AutoCloseable {
  private val pool =
      HikariDataSource().apply {
        jdbcUrl = requireNotNull(System.getenv("BENCH_DB_URL")) { "Use benchmarks/run.py" }
        username = "benchmark"
        password = "benchmark"
        maximumPoolSize = 1
        minimumIdle = 1
      }
  private val context = AnnotationConfigApplicationContext()
  private val jdbc = JdbcTemplate(pool)
  private val sql = SqlRepository(jdbc)
  private val modId = ModId("mod-00000000")
  private val fileId = FileId(UUID(0, 1))
  private val request = PageRequest.of(0, pageSize, Sort.by("id"))
  private val orm: JpaModRepository
  private val files: JpaFileRepository
  private val jpaTx: TransactionTemplate
  private val sqlTx = TransactionTemplate(DataSourceTransactionManager(pool))

  init {
    // This DSN is supplied only by the runner's isolated, disposable PostgreSQL container.
    require(pool.jdbcUrl == "jdbc:postgresql://db:5432/lab03?currentSchema=modweave") {
      "Only the runner's internal disposable database is supported"
    }
    try {
      pool.connection.use { connection ->
        connection.createStatement().use { it.execute("DROP SCHEMA IF EXISTS modweave CASCADE") }
        ScriptUtils.executeSqlScript(connection, ClassPathResource("init.sql"))
      }
      seed(size)
      context.registerBean(DataSource::class.java, java.util.function.Supplier { pool })
      context.register(PersistenceConfiguration::class.java)
      context.refresh()
      orm = context.getBean(JpaModRepository::class.java)
      files = context.getBean(JpaFileRepository::class.java)
      jpaTx = TransactionTemplate(context.getBean(JpaTransactionManager::class.java))
      verify(size)
    } catch (failure: Throwable) {
      close()
      throw failure
    }
  }

  fun detailJpa(): Mod = jpaTx.execute { orm.findById(modId, VersionStatus.APPROVED)!! }!!

  fun detailSql(): Mod = sqlTx.execute { sql.detail(modId.value) }!!

  fun searchJpa() = jpaTx.execute { orm.findAll("Mod", request, VersionStatus.APPROVED) }!!

  fun searchSql() = sqlTx.execute { sql.search("Mod", request.pageSize) }!!

  fun downloadJpa() {
    jpaTx.executeWithoutResult { files.incrementDownloads(fileId) }
  }

  fun downloadSql() {
    sqlTx.executeWithoutResult { sql.increment(fileId.value) }
  }

  fun mixedJpa() =
      jpaTx.execute {
        files.incrementDownloads(fileId)
        files.findById(fileId)!!
      }!!

  fun mixedSql() =
      sqlTx.execute {
        sql.increment(fileId.value)
        sql.file(fileId.value)
      }!!

  private fun canonical(mod: Mod) =
      mod.copy(
          versions =
              mod.versions
                  .sortedBy { it.id.value }
                  .map {
                    it.copy(files = it.files.sortedBy { file -> file.id.value }.toMutableList())
                  }
                  .toMutableList())

  private fun verify(size: Int) {
    val statistics =
        context
            .getBean(jakarta.persistence.EntityManagerFactory::class.java)
            .unwrap(SessionFactory::class.java)
            .statistics
    statistics.isStatisticsEnabled = true
    statistics.clear()
    val detail = detailJpa()
    val detailStatements = statistics.prepareStatementCount
    check(canonical(detail) == canonical(detailSql())) { "Detail results differ" }
    statistics.clear()
    val page = searchJpa()
    val pageStatements = statistics.prepareStatementCount
    val sqlPage = searchSql()
    check(
        page.copy(content = page.content.map(::canonical)) ==
            sqlPage.copy(content = sqlPage.content.map(::canonical))) {
          "Search results differ"
        }
    check(page.totalElements == (size - size / 4).toLong())
    check(detail.versions.size == 3 && detail.versions.all { it.files.size == 2 })
    // Verify both writes commit exactly one increment, and the mixed read sees that write.
    downloadJpa()
    check(sql.file(fileId.value).downloads == 1)
    downloadSql()
    check(sql.file(fileId.value).downloads == 2)
    check(mixedJpa().downloads == 3)
    check(mixedSql().downloads == 4)
    statistics.isStatisticsEnabled = false
    jdbc.update("UPDATE modweave.mod_files SET downloads = 0 WHERE id = ?", fileId.value)
    jdbc.execute("VACUUM ANALYZE modweave.mod_files")
    jdbc.execute("CHECKPOINT")
    println(
        "VERIFIED size=$size detail.jpa.sql=$detailStatements detail.sql.sql=4 " +
            "search.jpa.sql=$pageStatements search.sql.sql=5 download.sql=1 mixed.sql=2")
  }

  private fun seed(size: Int) {
    jdbc.update(
        "INSERT INTO modweave.users(username,name,email,password) VALUES ('author','Author','a@example.test','unused')")
    jdbc.update("INSERT INTO modweave.games VALUES ('game','Game',NULL,'image')")
    jdbc.update("INSERT INTO modweave.categories VALUES ('gameplay',NULL),('visual',NULL)")
    jdbc.update(
        """
        INSERT INTO modweave.mods
        SELECT 'mod-' || lpad(i::text,8,'0'), 'Mod ' || i, repeat('description ',20),
               'image', timestamp '2026-01-01' + i * interval '1 second', 'game', 'author'
        FROM generate_series(0, ? - 1) i
        """
            .trimIndent(),
        size)
    jdbc.update(
        """
        INSERT INTO modweave.mod_versions
        SELECT lpad(to_hex(i * 3 + v + 1),32,'0')::uuid, 'v' || v, 'changes',
               timestamp '2026-01-01',
               (CASE WHEN i % 4 = 3 THEN 'PENDING' WHEN v = 0 THEN 'APPROVED'
                     WHEN v = 1 THEN 'PENDING' ELSE 'REJECTED' END)::modweave.version_status,
               'mod-' || lpad(i::text,8,'0')
        FROM generate_series(0, ? - 1) i CROSS JOIN generate_series(0,2) v
        """
            .trimIndent(),
        size)
    jdbc.update(
        """
        INSERT INTO modweave.mod_files
        SELECT lpad(to_hex(i * 6 + v * 2 + f + 1),32,'0')::uuid, 'file.zip',
               'files/' || i || '/' || v || '/' || f, 0,
               lpad(to_hex(i * 3 + v + 1),32,'0')::uuid
        FROM generate_series(0, ? - 1) i CROSS JOIN generate_series(0,2) v CROSS JOIN generate_series(0,1) f
        """
            .trimIndent(),
        size)
    jdbc.update(
        "INSERT INTO modweave.mods_categories SELECT m.id,c.name FROM modweave.mods m CROSS JOIN modweave.categories c")
    jdbc.execute("ANALYZE")
  }

  override fun close() {
    try {
      context.close()
    } finally {
      pool.close()
    }
  }
}

@Configuration(proxyBeanMethods = false)
@EnableTransactionManagement
@EnableJpaRepositories(basePackages = ["git.walhay.modweave.api"])
@Import(JpaModRepository::class, JpaFileRepository::class)
class PersistenceConfiguration {
  @Bean
  fun entityManagerFactory(dataSource: DataSource) =
      LocalContainerEntityManagerFactoryBean().apply {
        setDataSource(dataSource)
        setPackagesToScan("git.walhay.modweave.api")
        jpaVendorAdapter = HibernateJpaVendorAdapter()
        setJpaPropertyMap(
            mapOf(
                "hibernate.hbm2ddl.auto" to "validate",
                "hibernate.cache.use_second_level_cache" to false,
                "hibernate.cache.use_query_cache" to false,
            ))
      }

  @Bean
  fun transactionManager(entityManagerFactory: jakarta.persistence.EntityManagerFactory) =
      JpaTransactionManager(entityManagerFactory)
}
