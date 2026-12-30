package lab03

import git.walhay.modweave.api.category.CategoryId
import git.walhay.modweave.api.common.paging.Page
import git.walhay.modweave.api.file.File
import git.walhay.modweave.api.file.FileId
import git.walhay.modweave.api.game.GameId
import git.walhay.modweave.api.mod.Mod
import git.walhay.modweave.api.mod.ModId
import git.walhay.modweave.api.user.UserId
import git.walhay.modweave.api.version.Version
import git.walhay.modweave.api.version.VersionId
import git.walhay.modweave.api.version.VersionStatus
import java.sql.ResultSet
import java.util.UUID
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.jdbc.core.RowMapper

/** Experimental SQL alternative; returns the same complete domain graph as JpaModRepository. */
class SqlRepository(private val jdbc: JdbcTemplate) {
  private val visible =
      "EXISTS (SELECT 1 FROM modweave.mod_versions v WHERE v.mod_id=m.id AND v.status='APPROVED')"
  private val modMapper = RowMapper { rs: ResultSet, _: Int ->
    Mod(
        ModId(rs.getString("id")),
        rs.getString("name"),
        rs.getString("description"),
        rs.getString("image_path"),
        rs.getTimestamp("creation_date").toLocalDateTime(),
        UserId(rs.getString("publisher_id")),
        GameId(rs.getString("game_id")))
  }
  private val fileMapper = RowMapper { rs: ResultSet, _: Int ->
    File(
        FileId(rs.getObject("id", UUID::class.java)),
        rs.getString("filename"),
        rs.getString("file_path"),
        rs.getInt("downloads"),
        VersionId(rs.getObject("mod_version_id", UUID::class.java)))
  }

  fun detail(id: String): Mod =
      hydrate(
              jdbc.query(
                  "SELECT m.* FROM modweave.mods m WHERE m.id=? AND $visible", modMapper, id))
          .single()

  fun search(name: String, size: Int): Page<Mod> {
    val filter = "lower(m.name) LIKE lower(concat('%', ?, '%')) AND $visible"
    val mods =
        jdbc.query(
            "SELECT m.* FROM modweave.mods m WHERE $filter ORDER BY m.id LIMIT ?",
            modMapper,
            name,
            size)
    val count =
        jdbc.queryForObject(
            "SELECT count(*) FROM modweave.mods m WHERE $filter", Long::class.java, name)!!
    return Page(hydrate(mods), 0, size, count, ((count + size - 1) / size).toInt())
  }

  private fun hydrate(mods: List<Mod>): List<Mod> {
    if (mods.isEmpty()) return mods
    val ids = mods.map { it.id.value }.toTypedArray()
    val placeholders = ids.joinToString(",") { "?" }
    val categories =
        jdbc
            .query(
                "SELECT mod_id,category_name FROM modweave.mods_categories WHERE mod_id IN ($placeholders)",
                RowMapper { rs, _ -> rs.getString(1) to CategoryId(rs.getString(2)) },
                *ids)
            .groupBy({ it.first }, { it.second })
    val versions =
        jdbc.query(
            "SELECT * FROM modweave.mod_versions WHERE mod_id IN ($placeholders)",
            RowMapper { rs, _ ->
              Version(
                  VersionId(rs.getObject("id", UUID::class.java)),
                  rs.getString("name"),
                  rs.getString("changes"),
                  rs.getTimestamp("upload_date").toLocalDateTime(),
                  VersionStatus.valueOf(rs.getString("status")),
                  ModId(rs.getString("mod_id")))
            },
            *ids)
    val files =
        jdbc
            .query(
                """
      SELECT f.* FROM modweave.mod_files f JOIN modweave.mod_versions v ON f.mod_version_id=v.id
      WHERE v.mod_id IN ($placeholders)
    """
                    .trimIndent(),
                fileMapper,
                *ids)
            .groupBy { it.versionId }
    val byMod =
        versions
            .map { it.copy(files = files[it.id].orEmpty().toMutableList()) }
            .groupBy { it.modId }
    return mods.map {
      it.copy(
          categories = categories[it.id.value].orEmpty().toSet(),
          versions = byMod[it.id].orEmpty().toMutableList())
    }
  }

  fun increment(id: UUID) {
    check(jdbc.update("UPDATE modweave.mod_files SET downloads=downloads+1 WHERE id=?", id) == 1)
  }

  fun file(id: UUID): File =
      jdbc.queryForObject("SELECT * FROM modweave.mod_files WHERE id=?", fileMapper, id)!!
}
