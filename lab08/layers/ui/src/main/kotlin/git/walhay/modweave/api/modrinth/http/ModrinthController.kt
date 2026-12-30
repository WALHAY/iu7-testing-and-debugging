package git.walhay.modweave.api.modrinth.http

import com.fasterxml.jackson.annotation.JsonCreator
import com.fasterxml.jackson.annotation.JsonFormat
import com.fasterxml.jackson.annotation.JsonIgnoreProperties
import com.fasterxml.jackson.annotation.JsonProperty
import git.walhay.modweave.api.modrinth.repository.ModrinthTag
import git.walhay.modweave.api.modrinth.repository.ModrinthTagRepository
import java.time.Instant
import java.util.Locale
import org.springframework.http.HttpStatus
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import org.springframework.web.server.ResponseStatusException
import tools.jackson.databind.PropertyNamingStrategies
import tools.jackson.databind.annotation.JsonNaming

@RestController
@RequestMapping("/integrations/modrinth")
class ModrinthController(
    private val client: ModrinthClient,
    private val tags: ModrinthTagRepository,
) {
  @GetMapping("/projects/{project}")
  fun getProject(@PathVariable project: String): ModrinthProject = client.getProject(project)

  @GetMapping("/projects/{project}/latest-release")
  fun getLatestRelease(
      @PathVariable project: String,
      @RequestParam gameVersion: String,
      @RequestParam loader: String,
  ): ModrinthRelease {
    val (minecraft, modLoader) = compatibility(gameVersion, loader)
    val versions = client.getVersions(project, minecraft, modLoader)

    return versions
        .filter {
          it.versionType == "release" && minecraft in it.gameVersions && modLoader in it.loaders
        }
        .maxByOrNull { it.datePublished }
        ?: throw ResponseStatusException(HttpStatus.NOT_FOUND, "No compatible Modrinth release")
  }

  @GetMapping("/projects/{project}/recommendations")
  fun getRecommendations(
      @PathVariable project: String,
      @RequestParam gameVersion: String,
      @RequestParam loader: String,
      @RequestParam(required = false) tag: String?,
  ): List<ModrinthRecommendation> {
    val (minecraft, modLoader) = compatibility(gameVersion, loader)
    val selected = tag?.let(::requireTag)
    val source = getProject(project)
    val sourceCategories = source.categories.orEmpty()
    require(selected == null || selected in sourceCategories) {
      "Tag '$selected' is absent from the Modrinth project"
    }
    val tagFacets =
        selected?.let { listOf("display_categories:$it") }
            ?: sourceCategories.map { "categories:$it" }
    if (tagFacets.isEmpty()) return emptyList()
    return client
        .search(tagFacets, RECOMMENDATION_LIMIT + 1, minecraft, modLoader)
        .filterNot { it.projectId == source.id }
        .take(RECOMMENDATION_LIMIT)
  }

  @GetMapping("/tags") fun getTags(): List<ModrinthTag> = tags.findAll()

  @GetMapping("/tags/{tag}/recommendations")
  fun getTagRecommendations(
      @PathVariable tag: String,
      @RequestParam gameVersion: String,
      @RequestParam loader: String,
  ): List<ModrinthRecommendation> {
    val (minecraft, modLoader) = compatibility(gameVersion, loader)
    val slug = requireTag(tag)
    return client
        .search(listOf("display_categories:$slug"), RECOMMENDATION_LIMIT, minecraft, modLoader)
        .take(RECOMMENDATION_LIMIT)
  }

  private fun requireTag(tag: String): String {
    val slug = tag.trim().lowercase(Locale.ROOT)
    require(slug.isNotEmpty()) { "tag must not be blank" }
    if (!tags.existsBySlug(slug)) {
      throw ResponseStatusException(HttpStatus.NOT_FOUND, "Unknown Modrinth tag: $slug")
    }
    return slug
  }

  private fun compatibility(gameVersion: String, loader: String): Pair<String, String> {
    val minecraft = gameVersion.trim()
    val modLoader = loader.trim().lowercase(Locale.ROOT)
    require(minecraft.isNotEmpty() && modLoader.isNotEmpty()) {
      "gameVersion and loader are required"
    }
    return minecraft to modLoader
  }
}

@JsonIgnoreProperties(ignoreUnknown = true)
data class ModrinthProject
@JsonCreator
constructor(
    @JsonProperty("id") val id: String,
    @JsonProperty("slug") val slug: String,
    @JsonProperty("title") val title: String,
    @JsonProperty("description") val description: String,
    @JsonProperty("categories") val categories: List<String>?,
)

@JsonIgnoreProperties(ignoreUnknown = true)
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy::class)
data class ModrinthRelease
@JsonCreator
constructor(
    @JsonProperty("id") val id: String,
    @JsonProperty("version_number") val versionNumber: String,
    @JsonProperty("game_versions") val gameVersions: List<String>,
    @JsonProperty("loaders") val loaders: List<String>,
    @JsonProperty("version_type") val versionType: String,
    @get:JsonFormat(shape = JsonFormat.Shape.STRING)
    @JsonProperty("date_published")
    val datePublished: Instant,
)

@JsonIgnoreProperties(ignoreUnknown = true)
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy::class)
data class ModrinthRecommendation
@JsonCreator
constructor(
    @JsonProperty("project_id") val projectId: String,
    @JsonProperty("slug") val slug: String,
    @JsonProperty("title") val title: String,
    @JsonProperty("description") val description: String,
    @JsonProperty("icon_url") val iconUrl: String?,
    @JsonProperty("downloads") val downloads: Long,
)
