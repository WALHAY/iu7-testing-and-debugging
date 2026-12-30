package git.walhay.modweave.api.auth.http.dto

import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size
import java.util.UUID

data class AuthRequestDto(
    @field:NotBlank @field:Size(max = 50) val username: String,
    @field:NotBlank @field:Size(max = 72) val password: String,
    val captchaId: UUID? = null,
    @field:Size(max = 16) val captchaAnswer: String? = null,
)
