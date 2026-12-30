package git.walhay.modweave.testutils

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class TestTypeDisplayNameGeneratorTest {
  private val generator = TestTypeDisplayNameGenerator()

  @Test
  fun `unannotated method uses the default label`() {
    assertEquals("Test", label(Unannotated::class.java))
  }

  @Test
  fun `method annotations keep their priority when several are present`() {
    assertEquals("Boundary condition", label(MultipleAnnotations::class.java))
  }

  @Test
  fun `class and method annotations participate in the same priority order`() {
    assertEquals("State transition", label(ClassAndMethodAnnotations::class.java))
  }

  private fun label(type: Class<*>): String =
      generator.generateDisplayNameForMethod(emptyList(), type, type.getDeclaredMethod("example"))

  private class Unannotated {
    fun example() {}
  }

  private class MultipleAnnotations {
    @CombinatorialTest @BoundaryConditionTest fun example() {}
  }

  @StateTransitionTest
  private class ClassAndMethodAnnotations {
    @InteractionTest fun example() {}
  }
}
