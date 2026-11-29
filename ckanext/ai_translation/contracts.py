"""What is sent to the AI for a translation and what it must answer: this extension's own contract with the model."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExtraText(BaseModel):
    """A further text field to translate (extra_fields.py): its source field name, its label for the AI, the text."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    label: str = Field(default="", max_length=120)
    text: str = Field(max_length=5000)
    markdown: bool = False


class TranslationRequest(BaseModel):
    """Metadata to translate from one language into one other, one request per target language. Nothing else is sent but
    the catalogue's glossary and guidance for that language. The result is only ever a suggestion that an editor
    approves."""

    model_config = ConfigDict(extra="forbid")

    source_language: str
    target_language: str
    title: str = ""
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    # Further text fields the portal has turned on; empty for most portals.
    fields: list[ExtraText] = Field(default_factory=list, max_length=8)
    glossary: dict[str, str] = Field(default_factory=dict)
    # The catalogue's own guidance for this language, e.g. "Use British English" (schema: translation_instructions).
    instructions: str = ""
    # The whole instruction to the model: None is the default text (prompts.DEFAULT_INSTRUCTIONS), a text is used as
    # it is, an empty one sends no instruction.
    catalogue_instructions: str | None = None

    @field_validator("keywords")
    @classmethod
    def remove_empty_keywords(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value and value.strip()]

    def is_empty(self) -> bool:
        return not (self.title.strip() or self.description.strip() or self.keywords
                    or any(f.text.strip() for f in self.fields))


class TranslationResponse(BaseModel):
    """The translation of the request's fields, empty where the source is.

    All three fields are required, with no defaults: the JSON schema sent to the model must list them as required. With
    defaults the schema has no ``required`` at all, and a strict-schema model may then answer with the title alone (seen
    live: "only the title got translated").
    """

    model_config = ConfigDict(extra="forbid")

    title: str
    description: str
    keywords: list[str]


class TranslatedText(BaseModel):
    """The translation of one further text field, by its name."""

    model_config = ConfigDict(extra="forbid")

    name: str
    text: str


class TranslationResponseWithFields(TranslationResponse):
    """The answer when the request has further fields: the three as before, and one entry per further field. Required,
    as above. Only asked for when there are further fields, so the call is unchanged for every other portal."""

    fields: list[TranslatedText]


def response_model(request: TranslationRequest):
    """The answer's model for a request."""
    return TranslationResponseWithFields if request.fields else TranslationResponse
