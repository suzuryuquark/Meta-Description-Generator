class GeminiServiceError(Exception):
    """An application-authored message, never an SDK response or exception string."""

    diagnostic_code = "GEMINI_FAILURE"
    retryable = False
    stop_batch = False
    status_code: int | None = None


class GeminiResponseError(GeminiServiceError):
    diagnostic_code = "GEMINI_INVALID_RESPONSE"
    retryable = True


class GeminiBlockedError(GeminiServiceError):
    diagnostic_code = "GEMINI_BLOCKED"
    stop_batch = True

    def __init__(self) -> None:
        super().__init__("AIの生成が制限されました。指示文や対象ページの内容を見直してください。")


class GeminiAPIError(GeminiServiceError):
    diagnostic_code = "GEMINI_API"
    stop_batch = True

    def __init__(self, status_code: int | None) -> None:
        self.status_code = (
            status_code if type(status_code) is int and 100 <= status_code <= 599 else None
        )
        code = self.status_code
        self.retryable = code in {408, 429} or (code is not None and 500 <= code <= 599)
        messages = {
            400: "Geminiへの要求を受け付けられません。APIキー・モデル・入力条件を確認してください。",
            401: "Geminiの認証に失敗しました。APIキーを確認してください。",
            403: "Geminiへのアクセスが許可されていません。APIキーとモデルの利用権限を確認してください。",
            404: "指定モデル等が見つかりません。モデル一覧を更新し、使用モデルを確認してください。",
            408: "Geminiへの要求がタイムアウトしました。時間をおいて再実行してください。",
            429: "AI APIの利用制限に達しました。時間をおいて再実行するか、利用枠を確認してください。",
        }
        message = messages.get(code) if code is not None else None
        if message is None:
            message = (
                "AIサービスで一時的なエラーが発生しました。時間をおいて再実行してください。"
                if self.retryable
                else "Gemini APIへの要求に失敗しました。設定と接続状態を確認してください。"
            )
        suffix = f" (HTTP {code})" if code is not None else ""
        super().__init__(message + suffix)
