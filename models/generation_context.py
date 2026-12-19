from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class GenerationContext:
    """In-memory input snapshot shared by one request's result cards; no credentials."""

    request_id: str
    domain: str
    path: str
    model_name: str
    instruction: str = field(repr=False)
    keywords: str = field(repr=False)
    tone: str
    output_language: str
    website_text: str = field(default="", repr=False)

    @property
    def url(self) -> str:
        return f"{self.domain}/{self.path}"
