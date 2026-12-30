package git.walhay.modweave.api.auth.http

import git.walhay.modweave.api.auth.AuthCaptcha
import git.walhay.modweave.api.auth.AuthChallenge
import git.walhay.modweave.api.auth.AuthenticationAttempt
import git.walhay.modweave.api.auth.AuthenticationService
import git.walhay.modweave.api.auth.http.dto.*
import git.walhay.modweave.config.JwtService
import git.walhay.modweave.config.VersionedUserDetails
import io.jsonwebtoken.JwtException
import jakarta.servlet.http.HttpServletRequest
import jakarta.validation.Valid
import org.springframework.http.HttpStatus
import org.springframework.security.core.AuthenticationException
import org.springframework.security.core.annotation.AuthenticationPrincipal
import org.springframework.security.core.userdetails.UserDetails
import org.springframework.security.core.userdetails.UserDetailsService
import org.springframework.web.bind.annotation.*
import org.springframework.web.server.ResponseStatusException

@RestController
@RequestMapping("/auth")
class AuthController(
    private val authentication: AuthenticationService,
    private val userDetailsService: UserDetailsService,
    private val jwtService: JwtService,
) {
  @ModelAttribute
  fun preventCaching(response: jakarta.servlet.http.HttpServletResponse) {
    response.setHeader("Cache-Control", "no-store")
  }

  @PostMapping("/login")
  @ResponseStatus(HttpStatus.ACCEPTED)
  fun login(
      @Valid @ModelAttribute dto: AuthRequestDto,
      request: HttpServletRequest
  ): AuthChallenge =
      authentication.login(
          dto.username,
          dto.password,
          AuthenticationAttempt(request.remoteAddr, dto.captchaId, dto.captchaAnswer))

  @PostMapping("/captcha")
  fun captcha(
      @Valid @ModelAttribute dto: CaptchaRequestDto,
      request: HttpServletRequest
  ): AuthCaptcha =
      authentication.captcha(dto.username, dto.purpose, AuthenticationAttempt(request.remoteAddr))

  @PostMapping("/verify")
  fun verify(
      @Valid @ModelAttribute dto: CodeRequestDto,
      request: HttpServletRequest
  ): TokenResponseDto {
    val account =
        authentication.verify(dto.challengeId, dto.code, AuthenticationAttempt(request.remoteAddr))
    val user = userDetailsService.loadUserByUsername(account.username)
    return createTokenResponse(user)
  }

  @PostMapping("/recovery")
  @ResponseStatus(HttpStatus.ACCEPTED)
  fun recovery(
      @Valid @ModelAttribute dto: RecoveryRequestDto,
      request: HttpServletRequest
  ): AuthChallenge =
      authentication.requestRecovery(
          dto.username, AuthenticationAttempt(request.remoteAddr, dto.captchaId, dto.captchaAnswer))

  @PostMapping("/recovery/confirm")
  @ResponseStatus(HttpStatus.NO_CONTENT)
  fun recover(@Valid @ModelAttribute dto: RecoveryConfirmDto, request: HttpServletRequest) {
    authentication.recover(
        dto.challengeId, dto.code, dto.newPassword, AuthenticationAttempt(request.remoteAddr))
  }

  @PostMapping("/password/change")
  @ResponseStatus(HttpStatus.NO_CONTENT)
  fun changePassword(
      @Valid @ModelAttribute dto: PasswordChangeDto,
      @RequestHeader(value = "Authorization", required = false) authorization: String?,
      request: HttpServletRequest,
  ) {
    val token =
        authorization?.takeIf { it.startsWith("Bearer ") }?.removePrefix("Bearer ")
            ?: throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Authentication required")
    val user = tokenUser(token) { jwtService.isAccessTokenValid(token, it) }
    val version =
        (user as? VersionedUserDetails)?.tokenVersion
            ?: throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid session")
    authentication.changePassword(
        user.username,
        version,
        dto.currentPassword,
        dto.newPassword,
        AuthenticationAttempt(request.remoteAddr, dto.captchaId, dto.captchaAnswer))
  }

  @GetMapping("/me")
  fun me(@AuthenticationPrincipal user: UserDetails?): Map<String, String> =
      mapOf(
          "username" to
              (user?.username
                  ?: throw ResponseStatusException(
                      HttpStatus.UNAUTHORIZED, "Authentication required")))

  @PostMapping("/refresh")
  fun refresh(@Valid @ModelAttribute dto: RefreshTokenRequestDto): TokenResponseDto =
      createTokenResponse(
          tokenUser(dto.refreshToken) { jwtService.isRefreshTokenValid(dto.refreshToken, it) })

  private fun tokenUser(token: String, validate: (UserDetails) -> Boolean): UserDetails =
      try {
        userDetailsService.loadUserByUsername(jwtService.extractUsername(token)).also {
          if (!validate(it)) throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid token")
        }
      } catch (_: JwtException) {
        throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid token")
      } catch (_: IllegalArgumentException) {
        throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid token")
      } catch (_: AuthenticationException) {
        throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid token")
      }

  private fun createTokenResponse(user: UserDetails): TokenResponseDto =
      TokenResponseDto(jwtService.generateAccessToken(user), jwtService.generateRefreshToken(user))
}
