"""Backward-compatible history records; absent legacy fields remain absent."""

from typing import TypedDict


class HistoryEntry(TypedDict, total=False):
    id: str
    url: str
    timestamp: str
    updated_at: str
    model: str
    status: str
    pattern: str
    title_tag: str
    description: str
    output_language: str
