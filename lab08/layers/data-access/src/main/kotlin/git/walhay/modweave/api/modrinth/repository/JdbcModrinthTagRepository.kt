package git.walhay.modweave.api.modrinth.repository

import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Repository

@Repository
class JdbcModrinthTagRepository(private val jdbc: JdbcTemplate) : ModrinthTagRepository {
  override fun findAll(): List<ModrinthTag> =
      jdbc.query("select slug, title, description from modweave.modrinth_tags order by slug") {
          row,
          _ ->
        ModrinthTag(row.getString("slug"), row.getString("title"), row.getString("description"))
      }

  override fun existsBySlug(slug: String): Boolean =
      jdbc.queryForObject(
          "select exists (select 1 from modweave.modrinth_tags where slug = ?)",
          Boolean::class.javaObjectType,
          slug) == true
}
