package git.walhay.modweave.api.modrinth.repository

data class ModrinthTag(val slug: String, val title: String, val description: String)

interface ModrinthTagRepository {
  fun findAll(): List<ModrinthTag>

  fun existsBySlug(slug: String): Boolean
}
