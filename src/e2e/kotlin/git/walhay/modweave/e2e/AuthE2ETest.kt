package git.walhay.modweave.e2e

import io.cucumber.junit.platform.engine.Constants.GLUE_PROPERTY_NAME
import org.junit.platform.suite.api.ConfigurationParameter
import org.junit.platform.suite.api.IncludeEngines
import org.junit.platform.suite.api.SelectClasspathResource
import org.junit.platform.suite.api.Suite

@Suite
@IncludeEngines("cucumber")
@SelectClasspathResource("features/authentication.feature")
@ConfigurationParameter(key = GLUE_PROPERTY_NAME, value = "git.walhay.modweave.e2e")
class AuthE2ETest
