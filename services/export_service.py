import csv
from collections.abc import Mapping, Sequence
from typing import Any


class ExportService:
    @staticmethod
    def spreadsheet_text(value: str) -> str:
        """Keep untrusted CSV cells literal without modifying stored metadata."""
        # Spreadsheet importers may ignore leading whitespace/control characters.
        first = next(
            (
                index
                for index, char in enumerate(value)
                if not char.isspace() and ord(char) > 32 and char not in ("\x7f", "\ufeff")
            ),
            len(value),
        )
        prefix = value[first:]
        if prefix.startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
        return value

    @staticmethod
    def export_history_to_csv(filepath: str, history: Sequence[Mapping[str, Any]]) -> None:
        if not history:
            raise ValueError("保存する履歴がありません")

        with open(filepath, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "日時",
                    "URL",
                    "使用モデル",
                    "状態",
                    "パターン",
                    "タイトルタグ",
                    "文字数",
                    "メタディスクリプション",
                    "文字数",
                ]
            )

            for entry in history:
                title = entry.get("title_tag", "")
                desc = entry.get("description", "")
                writer.writerow(
                    [
                        ExportService.spreadsheet_text(entry.get("timestamp", "")),
                        ExportService.spreadsheet_text(entry.get("url", "")),
                        ExportService.spreadsheet_text(entry.get("model", "")),
                        ExportService.spreadsheet_text(entry.get("status", "")),
                        ExportService.spreadsheet_text(entry.get("pattern", "")),
                        ExportService.spreadsheet_text(title),
                        len(title),
                        ExportService.spreadsheet_text(desc),
                        len(desc),
                    ]
                )
