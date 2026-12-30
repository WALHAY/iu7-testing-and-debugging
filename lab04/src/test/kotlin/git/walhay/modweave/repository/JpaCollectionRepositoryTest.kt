package git.walhay.modweave.api.collection.repository

import git.walhay.modweave.api.collection.Collection
import git.walhay.modweave.api.user.UserId
import git.walhay.modweave.testutils.InteractionTest
import git.walhay.modweave.testutils.StateTransitionTest
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.mockito.kotlin.any
import org.mockito.kotlin.doReturn
import org.mockito.kotlin.eq
import org.mockito.kotlin.mock
import org.mockito.kotlin.verify
import org.mockito.kotlin.whenever
import jakarta.persistence.EntityManager
import jakarta.persistence.LockModeType
import jakarta.persistence.Query

class JpaCollectionRepositoryTest {
  private val springData = mock<SpringDataCollectionRepository>()
  private val repository = JpaCollectionRepository(springData, mock<EntityManager>())

  @StateTransitionTest
  @Test
  fun `saves collection and maps entity`() {
    val collection = Collection("Favorites", "Saved mods", UserId("alice"))
    val entity = CollectionEntity.fromCollection(collection)
    val entityManager = mock<EntityManager>()
    val query = mock<Query>()
    doReturn(null)
        .doReturn(entity)
        .whenever(entityManager)
        .find(CollectionEntity::class.java, collection.id.value, LockModeType.PESSIMISTIC_WRITE)
    whenever(entityManager.createQuery(any<String>())).thenReturn(query)
    whenever(query.setParameter(any<String>(), any())).thenReturn(query)
    whenever(query.executeUpdate()).thenReturn(0)
    whenever(entityManager.find(CollectionEntity::class.java, collection.id.value)).thenReturn(entity)
    whenever(springData.save(any<CollectionEntity>()))
        .thenReturn(entity)

    assertEquals(collection.id, JpaCollectionRepository(springData, entityManager).save(collection).id)
    verify(springData).saveAndFlush(any<CollectionEntity>())
  }

  @InteractionTest
  @Test
  fun `finds collections by owner`() {
    val collection = Collection("Favorites", "Saved mods", UserId("alice"))
    whenever(
            springData.findAllByOwner(
                "alice", org.springframework.data.domain.PageRequest.of(0, 10)))
        .thenReturn(
            org.springframework.data.domain.PageImpl(
                listOf(CollectionEntity.fromCollection(collection))))

    val page =
        repository.findAllByUser(
            UserId("alice"), org.springframework.data.domain.PageRequest.of(0, 10))

    assertEquals(collection, page.content.single())
  }
}
