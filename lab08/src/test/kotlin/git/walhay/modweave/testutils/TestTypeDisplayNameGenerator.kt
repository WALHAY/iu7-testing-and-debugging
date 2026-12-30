package git.walhay.modweave.testutils

import java.lang.reflect.Method
import org.junit.jupiter.api.DisplayNameGenerator

@Suppress("DEPRECATION")
class TestTypeDisplayNameGenerator : DisplayNameGenerator {
  private val testTypes =
      listOf(
          BoundaryConditionTest::class.java to "Boundary condition",
          StateTransitionTest::class.java to "State transition",
          InteractionTest::class.java to "Interaction",
          DecisionTableTest::class.java to "Decision table",
          CombinatorialTest::class.java to "Combinatorial",
      )

  override fun generateDisplayNameForClass(testClass: Class<*>): String = testClass.simpleName

  override fun generateDisplayNameForNestedClass(nestedClass: Class<*>): String =
      nestedClass.simpleName

  override fun generateDisplayNameForMethod(
      enclosingInstanceTypes: List<Class<*>>,
      testClass: Class<*>,
      testMethod: Method,
  ): String = testType(testClass, testMethod)

  private fun testType(testClass: Class<*>, testMethod: Method): String {
    val match =
        testTypes.firstOrNull { (annotation, _) ->
          hasAnnotation(testClass, testMethod, annotation)
        }
    return match?.second ?: "Test"
  }

  private fun hasAnnotation(
      testClass: Class<*>,
      testMethod: Method,
      annotation: Class<out Annotation>
  ): Boolean =
      testMethod.isAnnotationPresent(annotation) || testClass.isAnnotationPresent(annotation)
}
