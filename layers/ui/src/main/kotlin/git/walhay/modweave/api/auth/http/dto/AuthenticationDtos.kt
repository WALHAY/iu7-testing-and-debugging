package git.walhay.modweave.api.auth.http.dto

import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size
import java.util.UUID

data class CodeRequestDto(
    val challengeId: UUID,
    @field:NotBlank @field:Size(max = 72) val code: String
)

data class RecoveryRequestDto(
    @field:NotBlank @field:Size(max = 50) val username: String,
    val captchaId: UUID? = null,
    @field:Size(max = 16) val captchaAnswer: String? = null,
)

data class CaptchaRequestDto(
    @field:NotBlank @field:Size(max = 50) val username: String,
    @field:NotBlank
    @field:jakarta.validation.constraints.Pattern(regexp = "LOGIN|RECOVERY|CHANGE")
    val purpose: String = "LOGIN",
)

data class RecoveryConfirmDto(
    val challengeId: UUID,
    @field:NotBlank @field:Size(max = 72) val code: String,
    @field:NotBlank @field:Size(min = 8, max = 72) val newPassword: String,
)

data class PasswordChangeDto(
    @field:NotBlank @field:Size(max = 72) val currentPassword: String,
    @field:NotBlank @field:Size(min = 8, max = 72) val newPassword: String,
    val captchaId: UUID? = null,
    @field:Size(max = 16) val captchaAnswer: String? = null,
)
