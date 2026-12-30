package git.walhay.modweave.testutils

import java.lang.reflect.Method
import org.junit.jupiter.api.DisplayNameGenerator

@Suppress("DEPRECATION")
class TestTypeDisplayNameGenerator : DisplayNameGenerator {
  override fun generateDisplayNameForClass(testClass: Class<*>): String =
      testClass.simpleName

  override fun generateDisplayNameForNestedClass(nestedClass: Class<*>): String =
      nestedClass.simpleName

  override fun generateDisplayNameForMethod(
      enclosingInstanceTypes: List<Class<*>>,
      testClass: Class<*>,
      testMethod: Method,
  ): String =
      testType(testClass, testMethod)

  private fun testType(testClass: Class<*>, testMethod: Method): String =
      when {
        testMethod.isAnnotationPresent(BoundaryConditionTest::class.java) ||
            testClass.isAnnotationPresent(BoundaryConditionTest::class.java) ->
            "Boundary condition"
        testMethod.isAnnotationPresent(StateTransitionTest::class.java) ||
            testClass.isAnnotationPresent(StateTransitionTest::class.java) ->
            "State transition"
        testMethod.isAnnotationPresent(InteractionTest::class.java) ||
            testClass.isAnnotationPresent(InteractionTest::class.java) ->
            "Interaction"
        testMethod.isAnnotationPresent(DecisionTableTest::class.java) ||
            testClass.isAnnotationPresent(DecisionTableTest::class.java) ->
            "Decision table"
        testMethod.isAnnotationPresent(CombinatorialTest::class.java) ||
            testClass.isAnnotationPresent(CombinatorialTest::class.java) ->
            "Combinatorial"
        else -> "Test"
      }
}
