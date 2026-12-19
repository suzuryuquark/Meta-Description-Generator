"""Offline diagnostic for the spawned HTTP worker in source and frozen builds."""

from services.fetch_errors import UrlValidationError
from services.website_fetch_service import WebsiteFetchService


def check_fetch_worker() -> int:
    """Return zero only when the real worker rejects loopback before HTTP access."""
    try:
        WebsiteFetchService().fetch("http://127.0.0.1/")
    except UrlValidationError:
        return 0
    except Exception:
        return 1
    return 1
