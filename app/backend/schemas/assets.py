import json
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from asset_reference_data import PropDimensions, stale_derived_paths
from .content import ATTR_KEYS_BY_KIND, AssetAttrKey, AssetOut, _image_purposes_of
from .enums import ASSET_KINDS, AssetGenOperation, AssetKind, VARIANT_KINDS, VariantType
from .jobs import JobEstimateIn


# ---------- 资产增强：人物档案、命名形态、资产生成与产物导入（迁移 0033） ----------

class AssetImageUpscaleIn(BaseModel):
    path: str
    model_name: str = "RealESRGAN_x4plus_anime_6B.pth"
    replace: bool = True


class AssetImagePurposeIn(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    variant_id: int | None = Field(default=None, gt=0)
    purpose: str = Field(default="", max_length=30)


AssetInboxSlot = Literal["front", "turnaround", "closeup", "back", "extra"]


class AssetInboxImageOut(BaseModel):
    asset_id: int
    asset_name: str
    slot: AssetInboxSlot | None
    purpose: str | None = None
    path: str


class AssetInboxSkippedOut(BaseModel):
    file: str
    reason: str


class AssetInboxImportOut(BaseModel):
    inbox_dir: str
    imported: list[AssetInboxImageOut]
    skipped: list[AssetInboxSkippedOut]


class AssetImageUpscaleOut(BaseModel):
    asset: AssetOut
    old_path: str
    new_path: str
    width: int
    height: int
    model_name: str
    replaced: bool


class AssetProfileIn(BaseModel):
    """人物文字档案，整体提交。

    和 `AssetIn` 一样不接受部分更新：同一个字段不留两个入口。
    长度上限比 `summary` 宽得多是有意的——档案就是要写成长文本，
    而 `summary` 在镜头选择器里当标题读，不该被三段小作文挤掉。
    """
    biography: str = Field(default="", max_length=4000)
    personality: str = Field(default="", max_length=4000)
    growth_arc: str = Field(default="", max_length=4000)
    # 与 asset.consistency_prompt 严格分开：这一条是"让文本模型怎么写这份设定"，
    # 那一条是"让图像模型画稳定"。合成一列，改履历就会顺手改掉定妆图的依据。
    text_prompt: str = Field(default="", max_length=2000)
    # 0055：人物专属 TTS 音色绑定（VoxCPM2 批量配音时自动带上）
    tts_voice: str = Field(default="", max_length=80)
    tts_rate: float = Field(default=1.0, ge=0.5, le=2.0)
    tts_mood: str = Field(default="", max_length=200)
    # 弱版本闸，同 AssetIn 的 `seen_version`：档案表没有自己的版本列，
    # 令牌由 `profile_version` 现算（资产时间打头＋档案各段）。
    seen_version: str = Field(default="", max_length=32)




class AssetProfileOut(BaseModel):
    asset_id: int
    # exists=False 表示"还没写过档案"，不是"数据缺失"：老人物升级后照样打得开。
    # 界面据此决定是提示"写一份"还是"编辑这份"，不弹错误条。
    exists: bool = False
    biography: str = ""
    personality: str = ""
    growth_arc: str = ""
    text_prompt: str = ""
    tts_voice: str = ""
    tts_rate: float = 1.0
    tts_mood: str = ""
    created_at: str = ""
    updated_at: str = ""
    # 弱版本令牌，由路由用 `profile_version` 现算填进来（档案表自己没有这一列）
    version: str = ""




class VariantIn(BaseModel):
    change_dims: list[str] = Field(default_factory=list, max_length=10)
    variant_type: VariantType
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(default="", max_length=2000)
    # 不给就排到最后（仓储在同一事务里数 MAX+1）
    sort_order: int | None = Field(default=None, ge=0, le=9999)




class VariantSwapIn(BaseModel, extra="forbid"):
    """只调顺序，不接收内容字段。"""
    swap_with: int = Field(gt=0, le=2**63 - 1)
    expected_sort_order: int = Field(ge=0, le=2**63 - 1)
    expected_other_sort_order: int = Field(ge=0, le=2**63 - 1)


class VariantTextSnapshot(BaseModel):
    variant_type: VariantType
    name: str
    prompt: str


class VariantUpdateIn(BaseModel):
    """整体更新。**没有 asset_id 字段**：形态挂在哪个资产不是可编辑项。"""
    change_dims: list[str] | None = Field(default=None, max_length=10)
    variant_type: VariantType
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(default="", max_length=2000)
    sort_order: int = Field(default=0, ge=0, le=9999)
    expected_text: VariantTextSnapshot | None = None

    @model_validator(mode="before")
    @classmethod
    def no_mixed_swap(cls, data):
        if isinstance(data, dict) and data.keys() & VariantSwapIn.model_fields.keys():
            raise ValueError("形态排序与内容保存请分开操作")
        return data




class VariantOut(BaseModel):
    stale_derived_paths: list[str] = Field(default_factory=list)
    id: int
    asset_id: int
    variant_type: str
    variant_type_label: str
    name: str
    prompt: str
    ref_images: list[str] = []
    change_dims: list[str] = []
    image_purposes: dict[str, str] = {}
    image_count: int = 0
    # 只用于追溯"这批图是哪次生成来的"：状态与成本回生成中心读，这里不存副本。
    # 作业被清掉时这一列会随外键置空，形态与图都还在。
    source_job_id: int | None = None
    sort_order: int
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row) -> "VariantOut":
        images = [p for p in json.loads(row["ref_images"] or "[]") if isinstance(p, str)]
        try:
            dims = json.loads(row["change_dims"] or "[]")
        except (KeyError, IndexError, TypeError, ValueError):
            dims = []
        dims = [item for item in dims if isinstance(item, str)] if isinstance(dims, list) else []
        return cls(
            id=row["id"], asset_id=row["asset_id"], variant_type=row["variant_type"],
            variant_type_label=VARIANT_KINDS.get(row["variant_type"], row["variant_type"]),
            name=row["name"], prompt=row["prompt"],
            ref_images=images, change_dims=dims, stale_derived_paths=stale_derived_paths(row, images),
            image_purposes=_image_purposes_of(row, images),
            image_count=len(images), source_job_id=row["source_job_id"],
            sort_order=row["sort_order"], created_at=row["created_at"],
            updated_at=row["updated_at"])




class AssetGenIn(BaseModel):
    """提交一次资产生成。走 `services.submit_job` 那唯一一条提交路。

    目标资产可以还没有（新建时在页上先生成再保存）：这时用 draft_* 三样拼提示词，
    作业只记项目、不记资产 id。等真要保存时再由 `asset:write` 那道门二次守卫，
    "草稿没绑资产"不等于"绕过保存权限"。
    """
    operation: AssetGenOperation
    target_asset_id: int | None = None
    target_variant_id: int | None = None
    # 任务模式（asset_studio.TEXT_MODES）。图像作业不看这一列，服务端会忽略。
    # 为什么默认 full：那是 0033 那一轮唯一的行为，老调用方不必跟着改。
    text_mode: str = Field(default="full", max_length=20)
    # text_mode=expand 时要扩写哪一段（biography / personality / growth_arc /
    # summary / consistency_prompt，按操作而定，服务端对着 OUTPUT_SPEC 判）。
    target_field: str = Field(default="", max_length=40)
    # text_mode=from_source 时的原文片段。上限比 instruction 宽一档：
    # 这一格装的是"依据"，不是"要求"；再长就不该靠它写设定，那是一整篇文档，
    # 归创作中心的抽取那条路（本轮边界见 §10）。
    source_excerpt: str = Field(default="", max_length=6000)
    instruction: str = Field(default="", max_length=2000)
    image_prompt: str = Field(default="", max_length=4000)
    draft_name: str = Field(default="", max_length=60)
    draft_summary: str = Field(default="", max_length=500)
    draft_consistency_prompt: str = Field(default="", max_length=1000)
    execution_mode: Literal["local", "cloud"] | None = None
    provider_code: str = Field(default="", max_length=80)
    model_code: str = Field(default="", max_length=120)
    engine_instance_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    params: dict = {}
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False
    idempotency_key: str | None = Field(default=None, max_length=120,
                                        pattern=r"^[A-Za-z0-9._:-]+$")




class AssetGenOut(BaseModel):
    """提交后的回执：界面拿 job_id 去查状态，不在本地演进度。"""
    job_id: int
    status: str
    status_label: str
    operation: str
    operation_label: str
    text_mode: str = ""
    text_mode_label: str = ""
    # 这一次实际请求模型输出哪几段（中文段名）。界面回显它，人才知道自己点的
    # 是"补三格"还是"重写全部"——模式选了但请求了几段看不见，就等于没说。
    sections: list[str] = []
    # 幂等命中：这条回执指向的是**已经在队列里的那条作业**，没有新建。
    reused: bool = False
    capability: str
    execution_mode: str
    provider_code: str
    model_code: str
    engine_instance_id: int | None = None
    cost_micros: int
    currency: str
    billable_status: str
    target_asset_id: int | None = None
    target_variant_id: int | None = None
    retry_of_job_id: int | None = None
    superseded_by_job_id: int | None = None
    created_at: str = ""
    finished_at: str = ""
    checkpoint: str = ""
    lora: str = ""
    note: str = ""


class AssetGenerationStepIn(BaseModel):
    purpose: str = Field(min_length=1, max_length=30)
    label: str = Field(default="", max_length=120)
    image_prompt: str = Field(min_length=1, max_length=4000)
    execution_mode: Literal["local", "cloud"]
    provider_code: str = Field(min_length=1, max_length=80)
    model_code: str = Field(min_length=1, max_length=120)
    engine_instance_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    params: dict = Field(default_factory=dict)
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False
    depends_on_first: bool = False


class AssetStepTemplateIn(BaseModel):
    key: Literal["character_turnaround"]
    version: int = Field(ge=1)
    style: Literal["2d", "25d", "3d"]
    budgets_micros: dict[
        Annotated[str, Field(pattern=r"^[A-Z]{3}$")],
        Annotated[int, Field(strict=True, ge=0, le=2_000_000_000_000)],
    ] = Field(default_factory=dict, max_length=2)
    preview_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


class AssetStepPreviewOut(BaseModel):
    template: AssetStepTemplateIn
    reference_path: str
    reference_sha256: str
    job_count: int
    costs_micros: dict[str, int]
    unknown_count: int
    blockers: list[str]
    steps: list[AssetGenerationStepIn]


class AssetGenerationBatchIn(BaseModel):
    template: AssetStepTemplateIn | None = None
    request_key: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    variant_id: int | None = Field(default=None, gt=0)
    steps: list[AssetGenerationStepIn] = Field(min_length=1, max_length=32)


class AssetGenerationStepOut(BaseModel):
    template: AssetStepTemplateIn | None = None
    reference_sha256: str | None = None
    id: int
    batch_id: int
    variant_id: int | None
    purpose: str
    label: str
    status: Literal["waiting", "blocked", "queued", "starting", "running", "cancel_requested",
                   "pending_import", "imported", "failed", "superseded"]
    job_id: int | None = None
    error: str = ""
    retryable: bool = False




class AssetGenPreviewOut(BaseModel):
    """作业结果 → 表单草稿。

    `can_fill` 由服务端判（作业成功＋产物读得到＋解析出至少一个字段），
    浏览器不自己判定——把模型输出直接写进表单再"看起来已保存"是最容易骗到人的一种失败。
    """
    job_id: int
    status: str
    status_label: str
    operation: str
    operation_label: str
    # 这一条作业当时是按哪种模式跑的（从 input_refs 读回来，不是界面现在选的那个）。
    text_mode: str = ""
    text_mode_label: str = ""
    can_fill: bool = False
    fields: dict[str, str] = {}
    raw: str = ""
    note: str = ""
    error_code: str = ""
    superseded_by_job_id: int | None = None
    error_message: str = ""
    target_asset_id: int | None = None
    target_variant_id: int | None = None
    retry_of_job_id: int | None = None


class AssetImageImportIn(BaseModel):
    """把某条已成功图像作业的第 N 个产物存进资产。

    只收 `job_id + artifact_index`，**不收任何路径字段**：文件在哪由服务端从
    作业产物清单里查，客户端连文件名都决定不了，也就决定不了删除范围。
    `variant_id` 给了就存进那个形态的图清单，不给就存进资产的基础参考图。
    `replace_purpose` 指定要在这组参考图中替换的同用途槽位。
    """
    job_id: int
    artifact_index: int = Field(default=0, ge=0, le=63)
    variant_id: int | None = None
    replace_purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)] | None = None




class AssetImageBatchIn(BaseModel):
    job_id: int = Field(gt=0)
    indexes: list[int] = Field(min_length=1, max_length=32)
    variant_id: int | None = Field(default=None, gt=0)


class AssetCandidateReviewIn(BaseModel):
    indexes: list[int] = Field(min_length=1, max_length=64)
    state: Literal["favorite", "archived", "pending"]


class AssetImageImportOut(BaseModel):
    asset_id: int
    variant_id: int | None = None
    path: str
    ref_images: list[str] = []
    image_count: int = 0
    source_job_id: int | None = None


class AssetReversePromptIn(BaseModel):
    """基于资产参考图反向生成一致性提示词的请求参数。"""
    image_paths: list[str] = Field(default_factory=list, max_length=4)
    provider: Literal["auto", "ollama", "chatgpt", "gemini", "dashscope"] = "auto"
    model: str | None = Field(default=None, max_length=120)
    language: Literal["zh", "en", "bilingual"] = "zh"


class AssetReversePromptOut(BaseModel):
    prompt: str
    provider: str
    model: str
    used_images: list[str] = []


class _AssetTextModelIn(BaseModel):
    kind: AssetKind = "character"
    execution_mode: Literal["auto", "local", "cloud"] = "auto"
    provider_code: str | None = Field(default=None, max_length=60)
    model_code: str | None = Field(default=None, max_length=120)


class AssetRandomCharacterIn(_AssetTextModelIn):
    """随机生成角色、场景或道具设定的请求参数。"""
    theme: str = Field(default="", max_length=200)


class AssetRandomCharacterOut(BaseModel):
    name: str
    summary: str
    tags: list[str] = []
    aliases: list[str] = []
    appearance_attrs: dict[str, str] = {}
    prop_dimensions: PropDimensions = Field(default_factory=PropDimensions)
    consistency_prompt: str
    image_prompt_en: str = ""
    provider: str
    model: str
    ollama_auto_started: bool = False


class AssetRerollAttrIn(_AssetTextModelIn):
    """单项重骰资产视觉属性的请求参数。"""
    field: AssetAttrKey
    current_attrs: dict[str, str] = Field(default_factory=dict)
    name: str = Field(default="", max_length=60)
    summary: str = Field(default="", max_length=500)
    theme: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _check_field_kind(self) -> "AssetRerollAttrIn":
        if self.field not in ATTR_KEYS_BY_KIND[self.kind]:
            raise ValueError(f"「{self.field}」不是{ASSET_KINDS[self.kind]}的视觉属性")
        return self


class AssetRerollAttrOut(BaseModel):
    field: AssetAttrKey
    value: str
    provider: str
    model: str
    ollama_auto_started: bool = False


class AssetBatchDeleteIn(BaseModel):
    """批量删除资产请求。"""
    asset_ids: list[int] = Field(min_length=1, max_length=200)


class AssetBatchDeleteFailedItem(BaseModel):
    asset_id: int
    name: str = ""
    status_code: int
    detail: str


class AssetBatchDeleteOut(BaseModel):
    deleted_ids: list[int] = []
    failed: list[AssetBatchDeleteFailedItem] = []


class AssetRefinePromptIn(_AssetTextModelIn):
    """通用文本补全 / 提示词扩写请求（支持 ChatGPT 套餐与全文本通道）。"""
    name: str = Field(default="", max_length=120)
    summary: str = Field(default="", max_length=600)
    draft_prompt: str = Field(default="", max_length=1000)
    instruction: str = Field(default="", max_length=600)


class AssetTranslatePromptIn(_AssetTextModelIn):
    consistency_prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class AssetTranslatePromptOut(BaseModel):
    image_prompt_en: str
    provider: str
    model: str


class AssetRefinePromptOut(AssetTranslatePromptOut):
    prompt: str
    ollama_auto_started: bool = False
