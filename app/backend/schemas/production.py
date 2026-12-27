from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------- 生产工作台（跨模块聚合，键最多的一组） ----------
#
# 这一组要注意两类键：
#   1. **动态键字典**：`by_status`（状态名→数）、`by_capability`（能力→数）、
#      `by_currency`（币种→金额）、`signs`（决策→数）、`disk.per`（产物类别→样本）。
#      这些**不能用固定字段接**，否则库里冒出第六类能力时字段会被静默剔掉。
#      一律用 `dict[str, ...]`：Pydantic 会原样保留任意键。
#   2. **可为 None 的数**：样本为 0 时不给 0，给 None（界面据此显示"暂无样本"）。
#      写成 `int = 0` 会把"没有数据"伪装成"数值是零"，那是两回事。


class ProductionEntry(BaseModel):
    """「去哪个模块、哪个二级页」。看板每一格都带一个。"""
    module: str = ""
    sub: int = 0




class ProductionEpisodeBrief(BaseModel):
    """一集在生产总览里的进度。"""
    episode_id: int
    seq: int = 0
    title: str = ""
    status: str = ""
    shots: int = 0
    videos_succeeded: int = 0
    composition_versions: int = 0
    delivered: bool = False
    delivery_mode: Literal["standard", "animatic"] = "standard"
    preview_confirmed: bool = False
    target_version: int = 0
    target_composition_id: int | None = None
    quality_status: Literal["unavailable", "unchecked", "stale", "failed", "pending", "passed"] = "unavailable"
    package_revision: int | None = None




class ProductionAssets(BaseModel):
    total: int = 0
    no_ref_image: int = 0
    no_consistency: int = 0
    character_without_variant: int = 0




class ProductionOverview(BaseModel):
    project_id: int
    episodes: int = 0
    delivered_episodes: int = 0
    progress: float | None = None
    current: ProductionEpisodeBrief | None = None
    per_episode: list[ProductionEpisodeBrief] = Field(default_factory=list)
    assets: ProductionAssets




class StageNumbers(BaseModel):
    done: int = 0
    total: int = 0
    pending: int = 0
    failed: int = 0
    blocked: int = 0


class ProductionStage(StageNumbers):
    key: str
    label: str = ""
    entry: ProductionEntry | None = None
    status: str = ""
    note: str = ""


class EpisodeStageNumbers(StageNumbers):
    episode_id: int
    status: str
    note: str
    entry: ProductionEntry


class ProjectStage(StageNumbers):
    key: str
    completed_episodes: int
    attention_episodes: int
    per_episode: list[EpisodeStageNumbers]




class ProductionNextTask(BaseModel):
    stage: str = ""
    label: str = ""
    count: int = 0
    status: str = ""
    note: str = ""
    entry: ProductionEntry | None = None




class ProductionCounts(BaseModel):
    documents: int = 0
    extraction_pending: int = 0
    assets_referenced: int = 0
    videos_succeeded: int = 0
    videos_failed: int = 0
    videos_retryable: int = 0
    unsigned: int = 0
    attention: int = 0
    composition_versions: int = 0




class ProductionShotTask(BaseModel):
    group: Literal["assets", "review", "rework", "failed"]
    shot_id: int
    seq: int
    note: str
    job_id: int | None = None
    source_job_id: int | None = None
    can_review: bool = False
    replacement_ready: bool = False
    optional: bool = False


class ProductionHandoff(BaseModel):
    """逐镜任务之外的具体落点。仅供导航，写入及预检仍在目标模块。"""
    kind: Literal["script", "novel", "parse", "storyboard", "video", "running", "attention", "audio", "audio_running",
                  "compose", "composing", "diagnose", "quality", "sign", "returned", "delivered"]
    note: str
    attention_kind: Literal["billing", "result"] | None = None
    shot_id: int | None = None
    seq: int | None = None
    job_id: int | None = None
    composition_id: int | None = None
    package_revision: int | None = None
    mode: Literal["standard", "animatic"] | None = None
    audio_kind: Literal["dialogue", "narration", "music", "sfx"] | None = None


class ProductionBoard(BaseModel):
    """一集的产线看板。`episode_id` 为 None 时是"还没有集"的空板。"""
    episode_id: int | None = None
    episode_seq: int | None = None
    episode_title: str = ""
    shots: int = 0
    stages: list[ProductionStage] = Field(default_factory=list)
    next_tasks: list[ProductionNextTask] = Field(default_factory=list)
    shot_tasks: list[ProductionShotTask] = Field(default_factory=list)
    handoffs: list[ProductionHandoff] = Field(default_factory=list)
    counts: ProductionCounts | None = None




class ProductionMemory(BaseModel):
    machine_total_gb: float | None = None
    # 动态键：能力 → 内存读数
    by_capability: dict[str, dict] = Field(default_factory=dict)
    # **dict 不是 str**：这里装的是"每类能力最多能并行几条"的分档依据，
    # 不是一个句子。初版按名字猜成 str，逐键比对时当场被 Pydantic 拒掉
    # （Input should be a valid string, input_value={}）——正好说明
    # 给聚合视图建模**必须测绘、不能凭印象**。
    parallel_reference: dict = Field(default_factory=dict)
    note: str = ""




class ProductionDisk(BaseModel):
    """磁盘读数。`diskplan.disk_readout()` 的形状，字段多是因为它要回答
    "还要多少、只剩多少、够不够"，每一项界面上都有位置。"""
    shots_missing: int = 0
    per: dict[str, dict] = Field(default_factory=dict)     # 动态键：产物类别
    estimated_need_bytes: int | None = None
    safety_ratio: float | None = None
    free_bytes: int | None = None
    floor_bytes: int | None = None
    min_free_gb: int | None = None
    basis: str = ""
    # **可为 None**：读不到盘余时不是 0，是"不知道"。
    shortfall_bytes: int | None = None
    has_sample: bool = False
    sentence: str = ""




class ProductionTeam(BaseModel):
    members: list[dict] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)




class ProductionMoney(BaseModel):
    by_currency: dict[str, float] = Field(default_factory=dict, description="币种对应主单位金额，分币种独立累计后保留至多四位小数")
    unpriced_cloud: int = 0
    by_currency_micros: dict[str, int] = Field(default_factory=dict)
    known_micros: dict[str, int] = Field(default_factory=dict)
    pending_micros: dict[str, int] = Field(default_factory=dict)
    result_attention: int = 0
    pending_cloud: int = 0
    cost_scope: str = ""




class VideoSample(BaseModel):
    profile: str | None = None
    mode: str
    provider: str
    model: str
    instance_id: int | None
    operation: str
    width: int | None
    height: int | None
    frames: int | None
    n: int
    ms: int | None


class ScheduleGroup(VideoSample):
    minutes: float | None


class ForecastGroup(VideoSample):
    cost_micros: int | None
    currency: str | None
    basis: str | None


class VideoBudgetIn(BaseModel):
    """只接收影响规格的参数，不接收客户端报价、耗时与显存读数。"""
    model_config = ConfigDict(extra="forbid", strict=True)
    instance_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    segment: bool = False
    last_frame: bool = False
    width: int = Field(default=1280, ge=256, le=4096)
    height: int = Field(default=704, ge=256, le=4096)
    frames: int = Field(default=49, ge=1, le=513)
    fps: int = Field(default=16, ge=1, le=60)
    steps: int = Field(default=20, ge=2, le=150)
    workflow_json: str = Field(default="", max_length=262144)


class VideoForecast(BaseModel):
    groups: list[ForecastGroup]
    minimum: int


class ProductionEstimate(BaseModel):
    """排期只展示整镜执行耗时。可比样本不足时保留分组与数量。"""
    groups: list[ScheduleGroup] = Field(default_factory=list)
    minimum: int = 2
    remaining_shots: int = 0
    sample_jobs: int = 0
    avg_ms_per_shot: float | None = None
    minutes: float | None = None
    minutes_if_all_new_prompts: float | None = None
    cold_prompt_count: int = 0
    warm_prompt_count: int = 0
    cold_extra_ms: int | None = None
    basis: str = ""




class ProductionRecovery(BaseModel):
    counts: dict[str, int]
    current_errors: list[dict] = Field(default_factory=list)


class ProductionStats(BaseModel):
    jobs_total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)      # 动态键：状态名
    # 动态键：能力名 → **一包计数**（total/succeeded/failed/needs_attention/
    # other/total_ms/timed/max_ms/avg_ms）。初版按名字猜成 `dict[str, int]`，
    # 被 Pydantic 当场拒掉——这就是"必须测绘"的第二个例子。
    by_capability: dict[str, dict] = Field(default_factory=dict)
    recovery: ProductionRecovery | None = None
    top_error_codes: list[dict] = Field(default_factory=list)
    retries: dict = Field(default_factory=dict)
    memory: ProductionMemory | None = None
    disk: ProductionDisk | None = None
    team: ProductionTeam | None = None
    money: ProductionMoney | None = None
    # **两层**：外层键是签字对象种类（`target_kind`，如 document/artifact），
    # 内层是决策（approved/rejected/returned）→ 数。
    # 初版只写了一层 `dict[str, int]`，被 Pydantic 拒掉（input_value={'approved': 1}）。
    signs: dict[str, dict[str, int]] = Field(default_factory=dict)
    estimate: ProductionEstimate | None = None
    not_computed: list[str] = Field(default_factory=list)




class ProjectProductionOut(BaseModel):
    overview: ProductionOverview
    board: ProductionBoard
    project_stages: list[ProjectStage] | None = None
    stats: ProductionStats
    # 这两项是**常量清单**（产线阶段表与对外状态词），随响应一起下发是为了
    # 让界面不用再抄一份；它们不由用户数据驱动。
    stages: list[dict] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)


class ContextOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    project_id: int | None = None
    episode_id: int | None = None


class PrecheckOut(BaseModel):
    """镜头/整集/合成前统一预检响应（保留全部预检明细键）。"""
    model_config = ConfigDict(extra="allow")


class WorkbenchAsset(BaseModel):
    id: int
    kind: str
    name: str
    images: int
    consistency_prompt: str
    updated_at: str


class WorkbenchVariant(BaseModel):
    id: int
    asset_id: int
    parent_name: str
    variant_type: str
    name: str
    prompt: str
    images: int


class WorkbenchRefs(BaseModel):
    assets: list[WorkbenchAsset]
    variants: list[WorkbenchVariant]
    missing_assets: list[int]
    missing_variants: list[int]


class WorkbenchReadiness(BaseModel):
    model_config = ConfigDict(extra="allow")
    job_id: int | None
    media_ok: bool
    signed_ok: bool
    source_ok: bool
    can_compose: bool
    blockers: list[dict]
    can_generate: bool
    generation_blockers: list[dict]


class ShotIndexItem(BaseModel):
    id: int
    seq: int
    summary: str


class ShotWorkbenchOut(BaseModel):
    """明确跨模块使用的引用与判定契约，保留其余生产档案。"""
    model_config = ConfigDict(extra="allow")
    shot_id: int
    project_id: int
    episode_id: int
    shot_index: list[ShotIndexItem]
    shot_frame_refs: dict[int, str] = Field(default_factory=dict)
    setting: dict
    refs: WorkbenchRefs
    compose_ready: WorkbenchReadiness
