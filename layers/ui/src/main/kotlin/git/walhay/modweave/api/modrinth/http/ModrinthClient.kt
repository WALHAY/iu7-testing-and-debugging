package git.walhay.modweave.api.modrinth.http

import com.fasterxml.jackson.annotation.JsonCreator
import com.fasterxml.jackson.annotation.JsonIgnoreProperties
import com.fasterxml.jackson.annotation.JsonProperty
import java.net.http.HttpClient
import java.time.Duration
import org.springframework.beans.factory.annotation.Value
import org.springframework.http.HttpHeaders
import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.http.client.JdkClientHttpRequestFactory
import org.springframework.stereotype.Component
import org.springframework.web.client.HttpClientErrorException
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientException
import org.springframework.web.server.ResponseStatusException
import tools.jackson.databind.json.JsonMapper

internal const val RECOMMENDATION_LIMIT = 5

@Component
class ModrinthClient(@Value("\${modrinth.base-url}") baseUrl: String) {
  private val json = JsonMapper.builder().build()
  private val client =
      RestClient.builder()
          .baseUrl(baseUrl)
          .defaultHeader(HttpHeaders.USER_AGENT, "ModWeave-Lab08/1.0")
          .requestFactory(
              JdkClientHttpRequestFactory(
                      HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build())
                  .apply { setReadTimeout(Duration.ofSeconds(5)) })
          .build()

  fun getProject(project: String): ModrinthProject =
      read(client.get().uri("/v2/project/{project}", project), ModrinthProject::class.java)

  fun getVersions(project: String, gameVersion: String, loader: String): Array<ModrinthRelease> =
      read(
          client
              .get()
              .uri(
                  "/v2/project/{project}/version?game_versions={gameVersions}&loaders={loaders}",
                  project,
                  json.writeValueAsString(listOf(gameVersion)),
                  json.writeValueAsString(listOf(loader))),
          Array<ModrinthRelease>::class.java)

  fun search(
      tagFacets: List<String>,
      limit: Int,
      gameVersion: String? = null,
      loader: String? = null,
  ): List<ModrinthRecommendation> {
    val facets = buildList {
      add(listOf("project_type:mod"))
      gameVersion?.let { add(listOf("versions:$it")) }
      loader?.let { add(listOf("categories:$it")) }
      add(tagFacets)
    }
    return read(
            client
                .get()
                .uri(
                    "/v2/search?facets={facets}&index=downloads&limit={limit}",
                    json.writeValueAsString(facets),
                    limit),
            ModrinthSearchResults::class.java)
        .hits
  }

  private fun <T : Any> read(request: RestClient.RequestHeadersSpec<*>, type: Class<T>): T =
      try {
        request.accept(MediaType.APPLICATION_JSON).retrieve().body(type)
            ?: throw ResponseStatusException(HttpStatus.BAD_GATEWAY, "Empty Modrinth response")
      } catch (e: HttpClientErrorException.NotFound) {
        throw ResponseStatusException(HttpStatus.NOT_FOUND, "Modrinth project not found", e)
      } catch (e: RestClientException) {
        throw ResponseStatusException(HttpStatus.BAD_GATEWAY, "Modrinth request failed", e)
      }
}

@JsonIgnoreProperties(ignoreUnknown = true)
private data class ModrinthSearchResults
@JsonCreator
constructor(@JsonProperty("hits") val hits: List<ModrinthRecommendation>)
