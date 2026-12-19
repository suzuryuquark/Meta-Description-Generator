class WebsiteFetchError(Exception):
    """Safe, user-facing failure of website retrieval."""


class UrlValidationError(WebsiteFetchError):
    """Malformed URL or disallowed destination."""


class UnsupportedContentTypeError(WebsiteFetchError):
    """Non-HTML response."""


class ResponseTooLargeError(WebsiteFetchError):
    """Response byte budget exceeded."""


class ExtractionLimitError(WebsiteFetchError):
    """HTML/metadata complexity or intermediate output budget exceeded."""


class FetchCancelledError(WebsiteFetchError):
    """The caller explicitly cancelled retrieval."""


class FetchDeadlineError(WebsiteFetchError):
    """The overall retrieval deadline elapsed."""
