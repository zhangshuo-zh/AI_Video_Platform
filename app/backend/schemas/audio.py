from pydantic import BaseModel, ConfigDict, Field

from .enums import AudioKind


class AudioClipIn(BaseModel):
    episode_id: int | None = None
    shot_id: int | None = None
    kind: AudioKind = "dialogue"
    speaker: str = Field(default="", max_length=80)
    text: str = Field(min_length=1, max_length=4000)
    notes: str = Field(default="", max_length=500)




class AudioClipUpdateIn(BaseModel):
    seen_version: str | None = Field(default=None, min_length=64, max_length=64)
    kind: AudioKind
    speaker: str = Field(default="", max_length=80)
    text: str = Field(min_length=1, max_length=4000)
    notes: str = Field(default="", max_length=500)




class AudioClipOut(BaseModel):
    draft_version: str | None = None
    id: int
    project_id: int
    episode_id: int | None
    episode_seq: int = 0
    episode_title: str = ""
    shot_id: int | None
    shot_seq: int = 0
    kind: str
    kind_label: str
    speaker: str
    text: str
    status: str
    status_label: str
    mix_enabled: bool = True
    offset_ms: int = 0
    clip_gain_db: float = 0
    mix_revision: int = 0
    artifact_index: int | None = None
    path: str | None = None
    duration_ms: int | None = None
    timestamps: list = []
    visemes: list = []
    job_id: int | None = None
    job_status: str | None = None
    job_error: str | None = None
    notes: str = ""
    created_at: str
    updated_at: str


class AudioCapabilitiesOut(BaseModel):
    """音频四类能力的真实状态响应（保留所有动态明细键）。"""
    model_config = ConfigDict(extra="allow")


class AudioBatchTtsIn(BaseModel):
    overwrite_existing: bool = False
    auto_submit: bool = False


class AudioBatchTtsOut(BaseModel):
    project_id: int
    episode_id: int
    created_clip_ids: list[int] = []
    submitted_job_ids: list[int] = []
    skipped_shot_ids: list[int] = []
    voice_bindings: dict[str, dict] = {}
    warnings: list[str] = []


class AudioLipSyncIn(BaseModel):
    shot_id: int | None = None
    execution_mode: str | None = None
    provider_code: str | None = None
    model_code: str | None = None
    prompt: str = Field(default="", max_length=1000)


class AudioLipSyncOut(BaseModel):
    clip_id: int
    shot_id: int
    job_id: int
    job_status: str
    provider_code: str
    model_code: str
    source_kind: str
    audio_path: str



class AudioLevelIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    clip_id: int = Field(gt=0, le=2**53 - 1)
    revision: int = Field(ge=0, le=2**53 - 1)
    enabled: bool
    offset_ms: int = Field(ge=0, le=3_600_000)
    gain_db: float = Field(ge=-60, le=12, allow_inf_nan=False)


class AudioMixIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[AudioLevelIn] = Field(min_length=1, max_length=128)


class AudioAuditionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_ms: int = Field(default=0, ge=0, le=86_400_000, strict=True)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class AudioDeskOut(BaseModel):
    shots: list[dict]
    voices: list[dict]
    tracks: list[dict]
    total_ms: int
    revision: str
