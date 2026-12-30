package git.walhay.modweave.api.modrinth.http

import git.walhay.modweave.api.mod.Mod
import git.walhay.modweave.api.modrinth.repository.ModrinthTagRepository
import java.util.Locale
import org.springframework.dao.DataAccessException
import org.springframework.stereotype.Service
import org.springframework.web.server.ResponseStatusException

@Service
class ModrinthRecommendations(
    private val client: ModrinthClient,
    private val tags: ModrinthTagRepository,
) {
  fun forMod(mod: Mod): List<ModrinthRecommendation> {
    if (!mod.gameId.value.equals("minecraft", ignoreCase = true) || mod.categories.isEmpty()) {
      return emptyList()
    }
    val categories = mod.categories.map { normalize(it.value) }.toSet()
    return try {
      val facets =
          tags
              .findAll()
              .filter { normalize(it.slug) in categories || normalize(it.title) in categories }
              .map { "display_categories:${it.slug}" }
      if (facets.isEmpty()) return emptyList()
      client.search(facets, RECOMMENDATION_LIMIT).take(RECOMMENDATION_LIMIT)
    } catch (_: DataAccessException) {
      emptyList()
    } catch (_: ResponseStatusException) {
      emptyList()
    }
  }

  private fun normalize(value: String): String = value.trim().lowercase(Locale.ROOT)
}
