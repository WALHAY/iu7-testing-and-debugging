package git.walhay.modweave.config

import git.walhay.modweave.api.auth.AuthAccount
import org.springframework.security.core.userdetails.User
import org.springframework.security.core.userdetails.UserDetails

class VersionedUserDetails(private val account: AuthAccount) :
    UserDetails by User.withUsername(account.username)
        .password(account.passwordHash)
        .roles(if (account.admin) "ADMIN" else "USER")
        .build() {
  val tokenVersion: Long = account.tokenVersion
}
