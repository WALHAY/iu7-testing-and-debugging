package git.walhay.modweave.e2e

import git.walhay.modweave.ModweaveApplication
import java.net.URI
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.time.Duration
import java.time.Instant
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.web.server.LocalServerPort
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.wait.strategy.Wait
import org.testcontainers.utility.MountableFile
import tools.jackson.databind.JsonNode
import tools.jackson.databind.json.JsonMapper

@SpringBootTest(
    classes = [ModweaveApplication::class],
    webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
abstract class ModrinthProjectScenario {
  companion object {
    @JvmStatic
    @DynamicPropertySource
    fun infrastructure(registry: DynamicPropertyRegistry) = CucumberApplication.properties(registry)
  }

  @LocalServerPort private var port = 0
  @Autowired private lateinit var jdbc: JdbcTemplate
  private val http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build()
  protected val json: JsonMapper = JsonMapper.builder().build()
  protected abstract val expectedTitle: String
  protected open val expectedRelease: String? = null
  protected open val expectedRecommendations: List<String>? = null
  protected open val expectedIndustrialMods: List<String>? = null
  protected open val expectedLocalCardRecommendations: List<String>? = null

  protected fun fetchApi(path: String): HttpResponse<String> =
      http.send(
          HttpRequest.newBuilder(URI("http://127.0.0.1:$port/api/v1/$path"))
              .timeout(Duration.ofSeconds(12))
              .build(),
          HttpResponse.BodyHandlers.ofString())

  protected fun fetch(path: String): HttpResponse<String> = fetchApi("integrations/modrinth/$path")

  protected fun fetchJson(path: String): JsonNode {
    val response = fetch(path)
    assertEquals(200, response.statusCode(), response.body())
    return json.readTree(response.body())
  }

  @Test
  fun `reads Sodium through the ModWeave HTTP API`() {
    val project = fetchJson("projects/sodium")
    assertEquals("AANobbMI", project.path("id").asString())
    assertEquals("sodium", project.path("slug").asString())
    assertEquals(expectedTitle, project.path("title").asString())
    assertTrue(project.path("description").asString().isNotBlank())
  }

  @Test
  fun `finds the latest stable release for Minecraft 1_21_1 and Fabric`() {
    val release = fetchJson("projects/sodium/latest-release?gameVersion=1.21.1&loader=fabric")
    assertTrue(release.path("id").asString().isNotBlank())
    assertEquals("release", release.path("version_type").asString())
    assertTrue(release.path("game_versions").any { it.asString() == "1.21.1" })
    assertTrue(release.path("loaders").any { it.asString() == "fabric" })
    assertTrue(release.path("version_number").asString().isNotBlank())
    Instant.parse(release.path("date_published").asString())
    expectedRelease?.let { assertEquals(it, release.path("version_number").asString()) }
  }

  protected fun recommendations(project: String, gameVersion: String = "1.21.1"): List<JsonNode> {
    val projects =
        fetchJson("projects/$project/recommendations?gameVersion=$gameVersion&loader=fabric")
    assertTrue(projects.isArray)
    return projects.toList()
  }

  @Test
  fun `recommends similar mods in download order`() {
    val projects = recommendations("sodium")
    assertTrue(projects.size in 1..5)
    assertTrue(projects.none { it.path("project_id").asString() == "AANobbMI" })
    assertTrue(projects.all { it.path("slug").asString().isNotBlank() })
    val downloads = projects.map { it.path("downloads").asLong() }
    assertEquals(downloads.sortedDescending(), downloads)
    expectedRecommendations?.let {
      assertEquals(it, projects.map { hit -> hit.path("slug").asString() })
    }
  }

  @Test
  fun `recommends mods by a selected category of Create`() {
    val source = fetchJson("projects/create")
    assertTrue(source.path("categories").any { it.asString() == "technology" })

    val response =
        fetchJson(
            "projects/create/recommendations?gameVersion=1.21.1&loader=neoforge&tag=technology")
    assertTrue(response.isArray)
    val projects = response.toList()
    assertTrue(projects.size in 1..5)
    val sourceId = source.path("id").asString()
    assertTrue(projects.none { it.path("project_id").asString() == sourceId })
    expectedIndustrialMods?.let {
      assertEquals(it, projects.map { hit -> hit.path("slug").asString() })
    }
  }

  protected fun seedLocalMod(modId: String, gameId: String, category: String) {
    jdbc.update(
        "insert into modweave.users (username, name, email, password) values (?, ?, ?, ?) on conflict do nothing",
        "lab08-author",
        "Lab 08 Author",
        "lab08@modweave.example",
        "unused")
    jdbc.update(
        "insert into modweave.games (id, name, description, image_path) values (?, ?, ?, ?) on conflict do nothing",
        gameId,
        gameId.replaceFirstChar(Char::titlecase),
        "Game for Lab 08 E2E",
        "images/$gameId.png")
    jdbc.update(
        "insert into modweave.categories (name, description) values (?, ?) on conflict do nothing",
        category,
        "Category $category")
    jdbc.update(
        "insert into modweave.mods (id, name, description, image_path, game_id, publisher_id) values (?, ?, ?, ?, ?, ?) on conflict do nothing",
        modId,
        "Mod $modId",
        "Local mod card for Modrinth recommendations",
        "images/$modId.png",
        gameId,
        "lab08-author")
    jdbc.update(
        "insert into modweave.mods_categories (mod_id, category_name) values (?, ?) on conflict do nothing",
        modId,
        category)
  }

  @Test
  fun `enriches a local Minecraft mod card with Modrinth recommendations`() {
    seedLocalMod("lab08-industrial-demo", "minecraft", "Индустриальные моды")
    val response = fetchApi("mods/lab08-industrial-demo")
    assertEquals(200, response.statusCode(), response.body())
    val card = json.readTree(response.body())
    assertEquals("lab08-industrial-demo", card.path("id").asString())
    val recommended = card.path("recommendations")
    assertTrue(recommended.isArray)
    val items = recommended.toList()
    assertTrue(items.size in 1..5)
    val downloads = items.map { it.path("downloads").asLong() }
    assertEquals(downloads.sortedDescending(), downloads)
    expectedLocalCardRecommendations?.let {
      assertEquals(it, items.map { hit -> hit.path("slug").asString() })
    }
  }
}

class ModrinthMockE2ETest : ModrinthProjectScenario() {
  override val expectedTitle = "Sodium (WireMock)"
  override val expectedRelease = "0.6.2-mock"
  override val expectedRecommendations =
      listOf("iris", "entityculling", "ferrite-core", "lithium", "immediatelyfast")
  override val expectedIndustrialMods =
      listOf("mekanism", "immersive-aircraft", "modern-industrialization", "quark")
  override val expectedLocalCardRecommendations = listOf("create") + expectedIndustrialMods

  companion object {
    private val mock by lazy {
      GenericContainer(
              "wiremock/wiremock:3.13.1@sha256:d61e7720f89483fdef5366843b58d1dfd06bcce5828179c9f2f54de5c28354b0")
          .withExposedPorts(8080)
          .withCopyFileToContainer(
              MountableFile.forClasspathResource("lab08/modrinth/mappings"),
              "/home/wiremock/mappings")
          .waitingFor(Wait.forHttp("/__admin/mappings").forStatusCode(200))
          .apply { start() }
    }

    @JvmStatic
    @DynamicPropertySource
    fun mockEndpoint(registry: DynamicPropertyRegistry) {
      registry.add("modrinth.base-url") { "http://${mock.host}:${mock.getMappedPort(8080)}" }
    }
  }

  @Test
  fun `returns 404 when upstream has no such project`() {
    assertEquals(404, fetch("projects/lab08-missing-project").statusCode())
  }

  @Test
  fun `returns 404 when no compatible version exists`() {
    assertEquals(
        404, fetch("projects/sodium/latest-release?gameVersion=1.8.9&loader=fabric").statusCode())
  }

  @Test
  fun `requires a nonblank loader`() {
    assertEquals(
        400, fetch("projects/sodium/latest-release?gameVersion=1.21.1&loader=").statusCode())
  }

  @Test
  fun `limits recommendations to five when source is absent from the search hits`() {
    val projects = recommendations("lab08-unlisted-mod")
    assertEquals(
        listOf("sodium", "iris", "entityculling", "ferrite-core", "lithium"),
        projects.map { it.path("slug").asString() })
  }

  @Test
  fun `returns an empty list when the search has no matches`() {
    assertTrue(recommendations("sodium", "1.8.9").isEmpty())
  }

  @Test
  fun `finds a compatible release for the first recommendation`() {
    val slug = recommendations("sodium").first().path("slug").asString()
    val release = fetchJson("projects/$slug/latest-release?gameVersion=1.21.1&loader=fabric")
    assertEquals("1.8.8-iris-mock", release.path("version_number").asString())
    assertEquals("release", release.path("version_type").asString())
  }

  @Test
  fun `lists the tag dictionary seeded in PostgreSQL`() {
    val tags = fetchJson("tags")
    assertEquals(19, tags.size())
    val technology = tags.single { it.path("slug").asString() == "technology" }
    assertEquals("Индустриальные моды", technology.path("title").asString())
    assertTrue(technology.path("description").asString().isNotBlank())
  }

  @Test
  fun `changes recommendations with the chosen catalog tag`() {
    val filters = "gameVersion=1.21.1&loader=neoforge"
    val technology = fetchJson("tags/technology/recommendations?$filters")
    val magic = fetchJson("tags/magic/recommendations?$filters")
    assertEquals(
        listOf("create") + expectedIndustrialMods,
        technology.toList().map { it.path("slug").asString() })
    assertEquals(
        listOf("waystones", "occultism"), magic.toList().map { it.path("slug").asString() })
  }

  @Test
  fun `returns 404 for a tag outside the dictionary`() {
    assertEquals(
        404,
        fetch("tags/lab08-unknown-tag/recommendations?gameVersion=1.21.1&loader=neoforge")
            .statusCode())
  }

  @Test
  fun `rejects a chosen tag that does not belong to the source mod`() {
    assertEquals(
        400,
        fetch("projects/create/recommendations?gameVersion=1.21.1&loader=neoforge&tag=magic")
            .statusCode())
  }

  @Test
  fun `returns empty recommendations on a local mod card without matching Modrinth tags`() {
    seedLocalMod("lab08-unmapped-demo", "minecraft", "Пользовательская категория")
    val response = fetchApi("mods/lab08-unmapped-demo")
    assertEquals(200, response.statusCode(), response.body())
    val recommended = json.readTree(response.body()).path("recommendations")
    assertTrue(recommended.isArray && recommended.isEmpty)
  }
}

@EnabledIfEnvironmentVariable(named = "LAB08_LIVE_E2E", matches = "true")
class ModrinthLiveE2ETest : ModrinthProjectScenario() {
  override val expectedTitle = "Sodium"
}
