import logging
from dataclasses import dataclass

from models.gemini_errors import GeminiAPIError, GeminiBlockedError, GeminiServiceError
from services.fetch_errors import WebsiteFetchError
from services.storage_service import HistoryStorageError, SettingsStorageError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ErrorNotice:
    message: str
    diagnostic_code: str
    title: str = "処理に失敗しました"
    stop_batch: bool = False
    retryable: bool = False
    status_code: int | None = None


def describe_error(exc: Exception) -> ErrorNotice:
    """Only application-authored boundary errors may supply display text."""
    if isinstance(exc, GeminiServiceError):
        title = "AI処理に失敗しました"
        if isinstance(exc, GeminiAPIError):
            if exc.status_code == 429:
                title = "クォータ制限に達しました"
            elif exc.retryable:
                title = "サービスが一時的に利用不可"
        elif isinstance(exc, GeminiBlockedError):
            title = "AIによる生成制限"
        return ErrorNotice(
            str(exc), exc.diagnostic_code, title, exc.stop_batch, exc.retryable, exc.status_code
        )
    if isinstance(exc, WebsiteFetchError):
        return ErrorNotice(str(exc), "WEB_FETCH_FAILURE")
    if isinstance(exc, HistoryStorageError):
        return ErrorNotice(str(exc), "HISTORY_FAILURE")
    if isinstance(exc, SettingsStorageError):
        return ErrorNotice(str(exc), "SETTINGS_FAILURE")
    return ErrorNotice(
        "処理に失敗しました。設定や接続状態、保存先を確認して再度お試しください。",
        "UNEXPECTED_FAILURE",
    )


def user_error_message(exc: Exception) -> str:
    return describe_error(exc).message


def record_error(notice: ErrorNotice) -> None:
    # Do not log message, context, URLs, exception repr, traceback or exc_info.
    logger.warning(
        "operation_failed code=%s http_status=%s retryable=%s",
        notice.diagnostic_code,
        notice.status_code,
        notice.retryable,
    )
