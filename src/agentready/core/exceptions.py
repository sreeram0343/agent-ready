"""Custom exceptions for AgentReady."""


class AgentReadyError(Exception):
    """Base exception for all AgentReady application errors."""


class InvalidURLError(AgentReadyError):
    """Raised when a URL fails validation."""


class WebsiteFetchError(AgentReadyError):
    """Raised when website content cannot be retrieved."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        *,
        retry_after: bool = False,
    ) -> None:

        # Store the HTTP status code for error handling.
        self.status_code = status_code
        self.rate_limited = status_code == 429 or retry_after

        # Pass the error message to the parent exception.
        super().__init__(message)


class WebsiteTimeoutError(WebsiteFetchError):
    """Raised when a website request exceeds its timeout."""


class HTMLParsingError(AgentReadyError):
    """Raised when HTML content cannot be parsed."""


class AnalysisError(AgentReadyError):
    """Raised when website analysis fails."""


class ScoringError(AgentReadyError):
    """Raised when readiness score calculation fails."""


class LLMError(AgentReadyError):
    """Raised when an LLM reasoning request fails safely."""


class LLMRateLimitError(LLMError):
    """Raised when the LLM rate limit or token budget is exceeded."""


class LLMTimeoutError(LLMError):
    """Raised when an LLM request exceeds its configured timeout."""


class LLMValidationError(LLMError):
    """Raised when LLM output fails schema or grounding validation."""
