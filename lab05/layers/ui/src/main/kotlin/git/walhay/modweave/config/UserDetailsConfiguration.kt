package git.walhay.modweave.config

import git.walhay.modweave.api.auth.AuthenticationService
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.security.core.userdetails.UserDetailsService
import org.springframework.security.core.userdetails.UsernameNotFoundException

@Configuration
class UserDetailsConfiguration(private val authentication: AuthenticationService) {
  @Bean
  fun userDetailsService(): UserDetailsService = UserDetailsService { username ->
    VersionedUserDetails(
        authentication.account(username) ?: throw UsernameNotFoundException("User not found"))
  }
}
