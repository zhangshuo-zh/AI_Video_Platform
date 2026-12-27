from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .jobs import JobEstimateIn


class ExtractFileIn(BaseModel):
    """离线 JSON 只读作候选，正文、项目与版本始终取自服务端。"""
    model_config = ConfigDict(extra="forbid")
    doc_id: int = Field(gt=0, le=2**53-1)
    base_version: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    raw: str = Field(min_length=2, max_length=1024 * 1024)


class ExtractSubmitIn(BaseModel):
    """提交一次抽取。正文永远从文档 id 读，前端不传路径、也不传全文。

    和 W11 的文档 AI 同一条纪律：单价来自清单，数量按“正文 + 输出上限”估算；
    必须带确认单并勾云端确认，否则不落 Job、不花钱。
    """
    project_id: int
    doc_id: int
    instruction: str = Field(default="", max_length=2000)
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False
    force: bool = False
    # 按次覆盖默认文本轨：必须成对给（只给一个由服务层报 422），
    # 不给就走 provider_config 的默认轨，行为与从前完全一致。
    provider: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=120)




class ExtractRunOut(BaseModel):
    id: int
    project_id: int
    doc_id: int | None
    doc_title: str
    job_id: int
    status: str
    status_label: str
    model_code: str
    prompt_version: str
    base_version: str
    current_version: str = ""
    stale: bool = False
    note: str = ""
    counts: dict = {}
    cost_micros: int | None = None
    currency: str | None = None
    billable_status: str = ""
    error_code: str | None = None
    error_message: str | None = None
    created_at: str
    deduped: bool = False




class ExtractItemOut(BaseModel):
    id: int
    run_id: int
    kind: str
    kind_label: str
    payload: dict
    confidence: float | None
    evidence: dict
    status: str
    status_label: str
    asset_id: int | None = None
    decided_by_name: str = ""
    decided_at: str | None = None




class ExtractAcceptIn(BaseModel):
    """确认入库时的覆盖值。只开放资产编辑面上真有意义的几项。"""
    skip_existing: bool = False
    seen_version: str = Field(default="", max_length=32)
    variant_asset_id: int | None = Field(default=None, gt=0)
    variant_name: str | None = Field(default=None, min_length=1, max_length=60)
    name: str | None = Field(default=None, max_length=60)
    summary: str | None = Field(default=None, max_length=500)
    consistency_prompt: str | None = Field(default=None, max_length=1000)
    aliases: list[str] | None = None
    tags: list[str] | None = None




class ExtractMergeIn(BaseModel):
    asset_id: int
    seen_version: str = Field(default="", max_length=32)




class ExtractRejectIn(BaseModel):
    reason: str = Field(default="", max_length=500)


class ExtractionOptionsOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    doc_id: int
    doc_title: str = ""
    episode_id: int | None = None
    version: str = ""
    chars: int = 0
    execution_mode: str = "cloud"
    provider: str = ""
    model: str = ""
    unit: str = ""
    unit_price_micros: int = 0
    currency: str = ""
    source: str = ""
    estimated_quantity: float | int = 0
    prompt_version: str = ""
    available_models: list[dict[str, Any]] = Field(default_factory=list)


class ExtractionDecisionOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    item: dict[str, Any]
    variant_id: int | None = Field(default=None, exclude_if=lambda v: v is None)


class MatchBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    item_id: int = Field(gt=0)
    token: str = Field(min_length=1, max_length=256)
    kind: str = ""
    asset_id: int


class ExtractShotImportIn(BaseModel):
    bindings: list[MatchBinding] = Field(default_factory=list, max_length=4000)
    match_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    episode_id: int | None = None
    item_ids: list[int] | None = None
    include_dialogue: bool = Field(default=False, strict=True)
    asset_item_ids: list[int] = Field(default_factory=list, max_length=180)


class ExtractShotImportOut(BaseModel):
    run_id: int
    episode_id: int
    created_shot_ids: list[int] = Field(default_factory=list)
    skipped_item_ids: list[int] = Field(default_factory=list)
    matched_assets: int = 0
    created_asset_ids: list[int] = Field(default_factory=list)
    dialogue_clip_ids: list[int] = Field(default_factory=list)

