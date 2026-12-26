"""Request schemas. JSON Schema copies are generated into shared/schemas/."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .paths import ID_PATTERN

# One scene must fit in a single provider call: Gemini 3.8 TTS returns at most
# 16,384 audio tokens at 25 tokens/second, about 10.9 minutes of speech.
MAX_TEXT = 8000
MAX_SCENES = 500
MAX_TURNS = 100
PREVIEW_TEXT = 300
LANGUAGES = {
    "en-US": "English (United States)",
    "en-GB": "English (United Kingdom)",
    "en-AU": "English (Australia)",
    "en-IN": "English (India)",
    "id-ID": "Indonesian (Indonesia)",
}


def _language(value: str) -> str:
    match = re.fullmatch(r"([A-Za-z]{2,3})[-_]([A-Za-z]{2})", value.strip())
    tag = f"{match[1].lower()}-{match[2].upper()}" if match else value
    if tag not in LANGUAGES:
        raise ValueError(f"unsupported language {value!r}; use one of {', '.join(LANGUAGES)}")
    return tag


def _text(value: str) -> str:
    if not value.strip():
        raise ValueError("text must not be blank")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value):
        raise ValueError("text contains control characters")
    return value


Language = Annotated[str, AfterValidator(_language), Field(examples=["en-US", "id-ID"])]
Text = Annotated[str, Field(min_length=1, max_length=MAX_TEXT), AfterValidator(_text)]
Id = Annotated[str, Field(pattern=ID_PATTERN)]
VoiceRef = Annotated[
    str,
    Field(
        min_length=1, max_length=200, description="Voice profile id, or 'google:<name>' for a provider voice."
    ),
]
ModelId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")]
Style = Annotated[str, Field(max_length=1000, description="How to perform the line (emotion, delivery).")]
Pace = Literal["slow", "normal", "fast"]
Name = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class DialogueTurn(Strict):
    speaker: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[\w][\w .'-]*$")]
    voice_id: VoiceRef
    text: Text
    style: Style | None = None


class Scene(Strict):
    id: Id
    text: Text | None = None
    dialogue: Annotated[list[DialogueTurn], Field(min_length=1, max_length=MAX_TURNS)] | None = None
    language: Language | None = None
    voice_id: VoiceRef | None = None
    model: ModelId | None = None
    style: Style | None = None
    pace: Pace | None = None
    speaker: Annotated[str, Field(max_length=40)] | None = Field(
        None, description="Label recorded in metadata."
    )
    output_filename: str | None = Field(None, max_length=104, description="Defaults to '<id>.wav'.")

    @model_validator(mode="after")
    def _one_kind(self) -> Scene:
        if (self.text is None) == (self.dialogue is None):
            raise ValueError("provide exactly one of 'text' or 'dialogue'")
        if self.dialogue:
            if self.voice_id:
                raise ValueError("dialogue scenes take voice_id on each turn, not on the scene")
            if sum(len(t.text) for t in self.dialogue) > MAX_TEXT:
                raise ValueError(f"dialogue text exceeds {MAX_TEXT} characters in total; split the scene")
            voices: dict[str, str] = {}
            for turn in self.dialogue:
                if voices.setdefault(turn.speaker, turn.voice_id) != turn.voice_id:
                    raise ValueError(f"speaker {turn.speaker!r} is given two different voices")
        return self


class BatchManifest(Strict):
    project_id: Id
    default_language: Language = "en-US"
    default_voice_id: VoiceRef | None = None
    default_model: ModelId | None = None
    default_style: Style | None = None
    scenes: Annotated[list[Scene], Field(min_length=1, max_length=MAX_SCENES)]

    @model_validator(mode="after")
    def _unique(self) -> BatchManifest:
        seen: set[str] = set()
        files: set[str] = set()
        for scene in self.scenes:
            if scene.id.lower() in seen:
                raise ValueError(f"duplicate scene id {scene.id!r}")
            seen.add(scene.id.lower())
            name = (scene.output_filename or f"{scene.id}.wav").lower()
            if name in files:
                raise ValueError(f"duplicate output filename {name!r}")
            files.add(name)
        return self


class BatchRequest(Strict):
    manifest: BatchManifest
    overwrite: bool = Field(False, description="Replace existing successful outputs of the selected scenes.")
    scene_ids: list[Id] | None = Field(None, description="Generate only these scenes of the manifest.")
    create_project: bool = Field(False, description="Create the project first if it does not exist.")


class GenerateRequest(Strict):
    """A single scene. Without scene_id a new one is assigned, so nothing is overwritten."""

    project_id: Id = "default"
    scene_id: Id | None = None
    text: Text | None = None
    dialogue: Annotated[list[DialogueTurn], Field(min_length=1, max_length=MAX_TURNS)] | None = None
    language: Language | None = None
    voice_id: VoiceRef | None = None
    model: ModelId | None = None
    style: Style | None = None
    pace: Pace | None = None
    speaker: Annotated[str, Field(max_length=40)] | None = None
    output_filename: str | None = Field(None, max_length=104)
    overwrite: bool = False


class PreviewRequest(Strict):
    voice_id: VoiceRef
    text: Annotated[str, Field(min_length=1, max_length=PREVIEW_TEXT), AfterValidator(_text)] | None = None
    language: Language | None = None
    model: ModelId | None = None
    style: Style | None = None
    pace: Pace | None = None


class ProjectCreate(Strict):
    name: Name
    id: Id | None = None
    description: Annotated[str, Field(max_length=2000)] = ""
    default_language: Language = "en-US"


class ProjectUpdate(Strict):
    name: Name | None = None
    description: Annotated[str, Field(max_length=2000)] | None = None
    default_language: Language | None = None
    archived: bool | None = None


class ScriptImport(Strict):
    filename: Annotated[str, Field(max_length=104)]
    content: Annotated[str, Field(min_length=1, max_length=1_000_000)]
    overwrite: bool = False


class _VoiceFields(Strict):
    additional_languages: list[Language] = []
    accent: Annotated[str, Field(max_length=200)] = ""
    character_description: Annotated[str, Field(max_length=2000)] = ""
    default_style: Style = ""
    default_pace: Pace = "normal"
    tags: Annotated[list[Annotated[str, Field(min_length=1, max_length=40)]], Field(max_length=20)] = []
    favorite: bool = False


class VoiceCreate(_VoiceFields):
    id: Id | None = None
    name: Name
    provider: Literal["google"] = "google"
    provider_voice_id: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")]
    language: Language = "en-US"


class VoiceUpdate(Strict):
    name: Name | None = None
    provider_voice_id: (
        Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")] | None
    ) = None
    language: Language | None = None
    additional_languages: list[Language] | None = None
    accent: Annotated[str, Field(max_length=200)] | None = None
    character_description: Annotated[str, Field(max_length=2000)] | None = None
    default_style: Style | None = None
    default_pace: Pace | None = None
    tags: Annotated[list[Annotated[str, Field(min_length=1, max_length=40)]], Field(max_length=20)] | None = (
        None
    )
    favorite: bool | None = None


class VoiceDuplicate(Strict):
    name: Name | None = None
    id: Id | None = None


class VoiceDesign(_VoiceFields):
    """Creates a voice at the provider from a description (Preview feature)."""

    id: Id | None = None
    name: Name
    prompt: Annotated[str, Field(min_length=10, max_length=2000)]
    language: Language = "en-US"
    gender: Literal["female", "male", "neutral"] | None = None
    model: ModelId | None = None
    base_voice: Annotated[str, Field(max_length=200, pattern=r"^[A-Za-z0-9_-]+$")] | None = None


class AudioRename(Strict):
    filename: Annotated[str, Field(max_length=104)]


class ExportRequest(Strict):
    format: Literal["mp3"] = "mp3"
    bitrate_kbps: Literal[96, 128, 192, 256, 320] = 192


class SoundUpdate(Strict):
    new_name: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    description: Annotated[str, Field(max_length=1000)] | None = None


class EditRequest(Strict):
    source: Annotated[str, Field(min_length=1, max_length=1000)] = Field(
        description="An audio id, PROJECT/SCENE, sfx:FILE or music:FILE."
    )
    start_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 0
    end_seconds: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = Field(
        None, description="Null means the end of the audio."
    )
    fade_in_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 0
    fade_out_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 0
    volume_percent: Annotated[float, Field(ge=1, le=400)] = Field(100, description="100 keeps the volume.")
    project_id: Id
    filename: Annotated[str, Field(max_length=104)]
    overwrite: bool = Field(False, description="Replace an earlier edit. Generated audio is never replaced.")


class SettingsUpdate(Strict):
    default_model: ModelId | None = None
    default_language: Language | None = None
    default_voice_id: VoiceRef | None = None
    output_sample_rate: Literal[0, 16000, 22050, 24000, 44100, 48000] | None = Field(
        None, description="0 keeps the provider's native rate."
    )
    output_channels: Literal[0, 1, 2] | None = Field(
        None, description="0 keeps the provider's native channels."
    )
    auto_export_mp3: bool | None = None
    concurrency: Annotated[int, Field(ge=1, le=8)] | None = None
    max_attempts: Annotated[int, Field(ge=1, le=6)] | None = None
    request_timeout_seconds: Annotated[int, Field(ge=10, le=900)] | None = None
    dialogue_gap_ms: Annotated[int, Field(ge=0, le=5000)] | None = None
    output_folder: Annotated[str, Field(max_length=500)] | None = Field(
        None,
        description="Holds the folders projects, sfx and background. Existing files are moved. Null or empty restores the default. "
        "Under WSL, Windows paths such as C:\\Audio are accepted.",
    )
    # Stored in .env; server fields need a restart.
    auth_mode: Literal["auto", "api_key", "adc"] | None = None
    google_project: Annotated[str, Field(pattern=r"^([a-z0-9.:-]{4,60})?$")] | None = None
    google_location: Annotated[str, Field(pattern=r"^[a-z0-9-]{2,40}$")] | None = None
    port: Annotated[int, Field(ge=1024, le=65535)] | None = None
    data_root: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class CredentialUpdate(Strict):
    api_key: Annotated[str, Field(min_length=20, max_length=300, pattern=r"^[\x21-\x7e]+$")] = Field(
        repr=False
    )
    storage: Literal["auto", "keyring", "env_file"] = "auto"


class ErrorBody(BaseModel):
    code: str
    message: str
    retryable: bool = False
    hint: str | None = None
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
