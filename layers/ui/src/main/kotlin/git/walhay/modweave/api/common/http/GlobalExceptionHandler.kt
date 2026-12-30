package git.walhay.modweave.api.common.http

import git.walhay.modweave.api.collection.exception.CollectionNotFoundException
import git.walhay.modweave.api.comment.exception.CommentNotFoundException
import org.springframework.dao.DataIntegrityViolationException
import org.springframework.http.HttpStatus
import org.springframework.http.ProblemDetail
import org.springframework.http.ResponseEntity
import org.springframework.security.access.AccessDeniedException
import org.springframework.security.core.AuthenticationException
import org.springframework.web.bind.annotation.ExceptionHandler
import org.springframework.web.bind.annotation.RestControllerAdvice

@RestControllerAdvice
class GlobalExceptionHandler {
  @ExceptionHandler(org.springframework.web.bind.MethodArgumentNotValidException::class)
  fun invalidFields(): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, "Invalid request fields")

  @ExceptionHandler(git.walhay.modweave.api.auth.AuthenticationFailure::class)
  fun authenticationFailure(
      e: git.walhay.modweave.api.auth.AuthenticationFailure
  ): ResponseEntity<ProblemDetail> {
    val problem = ProblemDetail.forStatusAndDetail(HttpStatus.valueOf(e.status), e.reason)
    problem.setProperty("errorCode", e.errorCode)
    val response = ResponseEntity.status(e.status).header("Cache-Control", "no-store")
    e.retryAfterSeconds?.let {
      problem.setProperty("retryAfterSeconds", it)
      response.header("Retry-After", it.toString())
    }
    return response.body(problem)
  }

  @ExceptionHandler(AccessDeniedException::class)
  fun accessDenied(): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.FORBIDDEN, "Access denied")

  @ExceptionHandler(AuthenticationException::class)
  fun authenticationFailed(): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.UNAUTHORIZED, "Invalid credentials")

  @ExceptionHandler(IllegalArgumentException::class)
  fun invalidArgument(e: IllegalArgumentException): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.BAD_REQUEST, e.message ?: "Invalid request")

  @ExceptionHandler(CollectionNotFoundException::class, CommentNotFoundException::class)
  fun notFound(): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.NOT_FOUND, "Resource not found")

  @ExceptionHandler(DataIntegrityViolationException::class)
  fun conflict(): ProblemDetail =
      ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT, "Request conflicts with existing data")
}
