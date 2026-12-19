from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, Field, RootModel, field_validator

TITLE_MAX_CHARS = 32
DESCRIPTION_MIN_CHARS = 100
DESCRIPTION_MAX_CHARS = 150
ENGLISH_DESCRIPTION_MAX_CHARS = 160
ENGLISH_DESCRIPTION_ACCEPTED_MAX_CHARS = 220
DESCRIPTION_STORAGE_MAX_CHARS = ENGLISH_DESCRIPTION_ACCEPTED_MAX_CHARS
SUGGESTION_COUNT = 3
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
DEFAULT_OUTPUT_LANGUAGE = "日本語"
OUTPUT_LANGUAGES = (DEFAULT_OUTPUT_LANGUAGE, "英語")


class MetaSuggestion(BaseModel):
    """A validated title and meta description proposal."""

    title: str = Field(min_length=1, description="提案パターンの特徴を表す短い名称")
    title_tag: str = Field(min_length=1, description="生成したタイトルタグ")
    description: str = Field(
        min_length=DESCRIPTION_MIN_CHARS,
        max_length=DESCRIPTION_STORAGE_MAX_CHARS,
        description="出力言語に応じた文字数範囲のmeta description",
    )

    @field_validator("title", "title_tag", "description")
    @classmethod
    def strip_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("生成結果の文字列フィールドを空にはできません")
        return stripped

    @field_validator("description")
    @classmethod
    def validate_stripped_description_length(cls, value: str) -> str:
        if not DESCRIPTION_MIN_CHARS <= len(value) <= DESCRIPTION_STORAGE_MAX_CHARS:
            raise ValueError(
                f"descriptionは{DESCRIPTION_MIN_CHARS}文字以上"
                f"{DESCRIPTION_STORAGE_MAX_CHARS}文字以下である必要があります"
            )
        return value


SuggestionList = Annotated[
    list[MetaSuggestion],
    Field(min_length=SUGGESTION_COUNT, max_length=SUGGESTION_COUNT),
]


class GenerationSuggestions(RootModel[SuggestionList]):
    """Exactly three validated metadata proposals."""


class RefinementResult(BaseModel):
    """A validated rewritten meta description."""

    description: str = Field(
        min_length=DESCRIPTION_MIN_CHARS,
        max_length=DESCRIPTION_STORAGE_MAX_CHARS,
        description="出力言語に応じた文字数範囲の修正後meta description",
    )

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str) -> str:
        stripped = value.strip()
        if not DESCRIPTION_MIN_CHARS <= len(stripped) <= DESCRIPTION_STORAGE_MAX_CHARS:
            raise ValueError(
                f"descriptionは{DESCRIPTION_MIN_CHARS}文字以上"
                f"{DESCRIPTION_STORAGE_MAX_CHARS}文字以下である必要があります"
            )
        return stripped


@dataclass(frozen=True, slots=True)
class GeminiModelInfo:
    """A model that can generate text through the Gemini API."""

    model_id: str
    display_name: str
    stage: str

    @property
    def option_label(self) -> str:
        return f"{self.display_name} [{self.stage}]"


def description_recommended_limits(output_language: str) -> tuple[int, int]:
    """Return the range shown as recommended in the UI and generation prompt."""
    maximum = ENGLISH_DESCRIPTION_MAX_CHARS if output_language == "英語" else DESCRIPTION_MAX_CHARS
    return DESCRIPTION_MIN_CHARS, maximum


def description_acceptance_limits(output_language: str) -> tuple[int, int]:
    """Return the hard range accepted from Gemini for an output language."""
    maximum = (
        ENGLISH_DESCRIPTION_ACCEPTED_MAX_CHARS
        if output_language == "英語"
        else DESCRIPTION_MAX_CHARS
    )
    return DESCRIPTION_MIN_CHARS, maximum


def description_length_requirements_text() -> str:
    """Return a shared user-facing summary of language-specific length rules."""
    japanese_min, japanese_max = description_recommended_limits("日本語")
    english_min, english_recommended_max = description_recommended_limits("英語")
    _, english_accepted_max = description_acceptance_limits("英語")
    return (
        f"description文字数: 日本語 {japanese_min}～{japanese_max}文字／"
        f"英語 {english_min}～{english_recommended_max}文字を推奨"
        f"（英語は{english_min}～{english_accepted_max}文字を受け入れ、"
        f"{english_recommended_max + 1}～{english_accepted_max}文字は警告表示）"
    )
