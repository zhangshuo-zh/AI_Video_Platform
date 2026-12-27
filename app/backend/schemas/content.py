import json
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from asset_reference_data import PropDimensions, clean_prop_dimensions, stale_derived_paths
from .enums import ASSET_KINDS, AssetKind, EpisodeStatus, ShotTransition
from .tokens import asset_version


def _image_purposes_of(row, images: list[str]) -> dict[str, str]:
    if "image_purposes" not in row.keys():
        return {}
    purposes = json.loads(row["image_purposes"])
    return {path: purposes[path] for path in images if path in purposes}


APPEARANCE_ATTR_KEYS = (
    "vibe_render",
    "body_age",
    "face_shape",
    "eyes_makeup",
    "hair_style",
    "hair_accessory",
    "outfit",
    "accessories",
)
AppearanceAttrKey = Literal[
    "vibe_render",
    "body_age",
    "face_shape",
    "eyes_makeup",
    "hair_style",
    "hair_accessory",
    "outfit",
    "accessories",
]
SceneAttrKey = Literal[
    "vibe_render",
    "space_layout",
    "architecture",
    "lighting_weather",
    "palette_material",
    "focal_landmarks",
]
PropAttrKey = Literal[
    "vibe_render",
    "shape_scale",
    "material_craft",
    "color_finish",
    "wear_detail",
    "functional_parts",
]
AssetAttrKey = AppearanceAttrKey | SceneAttrKey | PropAttrKey
ATTR_KEYS_BY_KIND = {
    "character": APPEARANCE_ATTR_KEYS,
    "scene": get_args(SceneAttrKey),
    "prop": get_args(PropAttrKey),
}


def clean_appearance_attrs(raw: object, kind: str = "character") -> dict[str, str]:
    """仅保留该资产类型的结构化属性，并裁剪空白与长度。"""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key in ATTR_KEYS_BY_KIND.get(kind, ()):
        val = raw.get(key)
        if val is None:
            continue
        text = str(val).strip()[:200]
        if text:
            out[key] = text
    return out


def _appearance_attrs_of(row) -> dict[str, str]:
    if "appearance_attrs" not in row.keys():
        return {}
    raw = row["appearance_attrs"]
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return clean_appearance_attrs(parsed, row["kind"])


class EpisodeIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)


class ShotReorderIn(BaseModel):
    shot_ids: list[int] = Field(min_length=1, max_length=500)
    expected_shot_ids: list[int] | None = Field(
        default=None, min_length=1, max_length=500,
        description="调整前的整集镜头 ID 顺序。已变化时返回 409，旧客户端可省略。")


class EpisodeReorderIn(BaseModel):
    episode_ids: list[int] = Field(min_length=1, max_length=500)




class EpisodeAssetPresetIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    asset_ids: list[int] = Field(default_factory=list, max_length=40)
    variant_ids: list[int] = Field(default_factory=list, max_length=40)


class SceneImageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: int = Field(gt=0)
    variant_id: int | None = Field(default=None, gt=0)
    path: str = Field(min_length=1, max_length=300)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    purpose: str = Field(max_length=100)
    label: str = Field(min_length=1, max_length=300)


class SceneTargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shot_id: int = Field(gt=0)
    expected_revision: int = Field(gt=0, strict=True)


class SceneReferencesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    expected_version: str | None = Field(default=None, max_length=64)
    model_key: str = Field(min_length=1, max_length=160)
    first: SceneImageIn
    last: SceneImageIn | None = None
    targets: list[SceneTargetIn] = Field(min_length=1, max_length=100)


class ShotReferenceChangeIn(BaseModel):
    shot_id: int = Field(gt=0)
    field: Literal["first_frame_image", "last_frame_image"]
    expected: str = Field(max_length=500)


class AssetReferenceReplacementIn(BaseModel):
    old_path: str = Field(min_length=1, max_length=500)
    new_path: str = Field(min_length=1, max_length=500)
    changes: list[ShotReferenceChangeIn] = Field(min_length=1, max_length=100)


class EpisodeStatusIn(BaseModel):
    status: EpisodeStatus




class EpisodeOut(BaseModel):
    id: int
    project_id: int
    seq: int
    title: str
    status: str
    shot_count: int = 0

    @classmethod
    def from_row(cls, row) -> "EpisodeOut":
        return cls(id=row["id"], project_id=row["project_id"], seq=row["seq"],
                   title=row["title"], status=row["status"],
                   shot_count=row["shot_count"] if "shot_count" in row.keys() else 0)




class ShotReferenceRequirement(BaseModel):
    asset_id: int = Field(gt=0)
    variant_id: int | None = Field(default=None, gt=0)
    purpose: str = Field(min_length=1, max_length=30, pattern=r"^[^\r\n]+$")


class _ShotFields(BaseModel):
    """创建、整镜保存和局部编辑共用的可写字段。"""
    prompt: str = Field(default="", max_length=2000)
    duration: float = Field(default=5, gt=0, le=60)
    asset_ids: list[int] = []
    # 0034：这一镜用的是这个资产的**哪一个形态**（人物的哪套衣服）。
    # 服务端会保证父资产同时出现在 asset_ids 里，见 routers/content._checked_variant_ids。
    variant_ids: list[int] = []
    reference_requirements: list[ShotReferenceRequirement] | None = Field(default=None, max_length=120)
    # 0037：镜头设定五栏（任务书 §6.1 第一阶段）。全部可留空——它们是给人看的
    # 生产语言，今天没有任何执行器读它们，所以**不进源版本指纹**：
    # 补填一个景别不该把这一镜已经签过字的产物判成过期。
    shot_size: str = Field(default="", max_length=40)
    camera_move: str = Field(default="", max_length=40)
    aspect: str = Field(default="", max_length=20)
    style: str = Field(default="", max_length=60)
    negative_prompt: str = Field(default="", max_length=2000)
    trim_in_ms: int = Field(default=0, ge=0)
    trim_out_ms: int = Field(default=0, ge=0)
    transition: ShotTransition = "cut"
    first_frame_image: str = Field(default="", max_length=300)
    last_frame_image: str = Field(default="", max_length=300)


class ShotIn(_ShotFields):
    summary: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _check_trim_window(self) -> "ShotIn":
        if self.trim_out_ms > 0 and self.trim_out_ms <= self.trim_in_ms:
            raise ValueError("出场点必须大于入场点")
        return self




class ShotUpdateIn(ShotIn):
    expected_revision: int | None = Field(default=None, gt=0, strict=True)


class ShotPatchIn(_ShotFields):
    """只把显式提交的字段合并进当前镜头，再按 ShotIn 校验完整剪辑区间。"""
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(gt=0, strict=True)
    summary: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _explicit_changes(self) -> "ShotPatchIn":
        changed = self.model_fields_set - {"expected_revision"}
        if not changed:
            raise ValueError("请至少提交一个要修改的镜头字段")
        if any(getattr(self, key) is None for key in changed):
            raise ValueError("镜头字段不能为 null，请用空字符串或空列表清空")
        return self


class AdoptedVideoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    artifact_index: int = Field(ge=0, strict=True)
    artifact_version: str = Field(min_length=1, max_length=128)
    review_id: int = Field(gt=0, strict=True)


class ShotCutIn(BaseModel):
    """显式 null 撤回。省略裁切时保留原剪点，避免采用动作悄悄重置粗剪。"""
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(gt=0, strict=True)
    selection: AdoptedVideoIn | None
    trim_in_ms: int | None = Field(default=None, ge=0, strict=True)
    trim_out_ms: int | None = Field(default=None, ge=0, strict=True)
    transition: ShotTransition | None = None


class ShotExtractFrameIn(BaseModel):
    position: Literal["last", "first"] = "last"
    offset_ms: int | None = Field(default=None, ge=0)
    job_id: int | None = Field(default=None, gt=0)
    apply_to_next_shot: bool = True
    apply_to_self_last_frame: bool = False
    artifact_index: int | None = Field(default=None, ge=0, strict=True)
    expected_artifact_version: str | None = Field(default=None, min_length=1, max_length=64)
    expected_revision: int | None = Field(default=None, gt=0, strict=True)
    expected_next_shot_id: int | None = Field(default=None, gt=0, strict=True)
    expected_next_revision: int | None = Field(default=None, gt=0, strict=True)


class ShotExtractFrameOut(BaseModel):
    shot_id: int
    next_shot_id: int | None = None
    frame_path: str
    frame_url: str
    applied_to_next_shot: bool = False
    applied_to_self_last_frame: bool = False




class ContextIn(BaseModel):
    """当前上下文：项目 × 集。两个都可为空（清空上下文是合法操作）。"""
    project_id: int | None = None
    episode_id: int | None = None




class ShotJobLatest(BaseModel):
    id: int
    capability: str
    status: str


class ShotCapabilitySummary(BaseModel):
    id: int
    status: str
    total: int


class ShotJobPreview(BaseModel):
    job_id: int
    capability: Literal["video", "image"]
    index: int
    artifact_version: str


class ShotJobSummary(BaseModel):
    total: int = 0
    latest: ShotJobLatest | None = None
    by_capability: dict[str, ShotCapabilitySummary] = Field(default_factory=dict)
    preview: ShotJobPreview | None = None


class ContinuityVariant(BaseModel):
    id: int
    name: str


class ContinuityAsset(BaseModel):
    id: int
    kind: AssetKind
    name: str
    variants: list[ContinuityVariant]


class ShotOut(BaseModel):
    id: int
    episode_id: int
    seq: int
    revision: int
    summary: str
    prompt: str
    duration: float
    asset_ids: list[int]
    variant_ids: list[int] = []
    reference_requirements: list[ShotReferenceRequirement] = Field(default_factory=list)
    shot_size: str = ""
    camera_move: str = ""
    aspect: str = ""
    style: str = ""
    negative_prompt: str = ""
    trim_in_ms: int = 0
    trim_out_ms: int = 0
    transition: str = "cut"
    first_frame_image: str = ""
    last_frame_image: str = ""
    # 形态 id → 「父资产名 · 形态名」。分镜表要把 #57 翻成人话，
    # 让浏览器再为一串 id 逐个回查形态就是 N+1；列表接口一次带出来。
    variant_labels: dict[int, str] = {}
    # null 表示未读取或不可见，空数组表示本镜未关联可用资产。
    continuity_assets: list[ContinuityAsset] | None = None
    # 这一镜最新的成功作业是不是基于旧版分镜／资产生成的。只读标记，
    # 不参与编辑回写。
    source_stale: bool = False
    # 列表按需加载。未读取或不可见用 null，只有 total=0 表示没有作业。
    job_summary: ShotJobSummary | None = None

    @classmethod
    def from_row(cls, row, source_stale: bool = False,
                 variant_labels: dict[int, str] | None = None,
                 continuity_assets: list[ContinuityAsset] | None = None,
                 job_summary: ShotJobSummary | None = None) -> "ShotOut":
        keys = row.keys()
        return cls(id=row["id"], episode_id=row["episode_id"], seq=row["seq"],
                   revision=int(row["revision"]) if "revision" in keys else 1,
                   summary=row["summary"], prompt=row["prompt"],
                   duration=row["duration"],
                   asset_ids=json.loads(row["asset_ids"] or "[]"),
                   variant_ids=(json.loads(row["variant_ids"] or "[]")
                                if "variant_ids" in keys else []),
                   # 0037 的镜头设定五栏：老库/老夹具可能还没有这些列，
                   # 读不到就按空串给——它们是给人看的，不是判据，缺了不该报错。
                   shot_size=(row["shot_size"] if "shot_size" in keys else ""),
                   camera_move=(row["camera_move"] if "camera_move" in keys else ""),
                   aspect=(row["aspect"] if "aspect" in keys else ""),
                   style=(row["style"] if "style" in keys else ""),
                   negative_prompt=(row["negative_prompt"]
                                    if "negative_prompt" in keys else ""),
                   trim_in_ms=(int(row["trim_in_ms"] or 0)
                               if "trim_in_ms" in keys else 0),
                   trim_out_ms=(int(row["trim_out_ms"] or 0)
                                if "trim_out_ms" in keys else 0),
                   transition=((row["transition"] if "transition" in keys else "cut")
                               or "cut"),
                   first_frame_image=(row["first_frame_image"]
                                      if "first_frame_image" in keys else ""),
                   last_frame_image=(row["last_frame_image"]
                                     if "last_frame_image" in keys else ""),
                   reference_requirements=(json.loads(row["reference_requirements"])
                                           if "reference_requirements" in keys else []),
                   variant_labels=variant_labels or {},
                   continuity_assets=continuity_assets,
                   source_stale=bool(source_stale), job_summary=job_summary)




class AssetIn(BaseModel):
    kind: AssetKind
    name: str = Field(min_length=1, max_length=60)
    summary: str = Field(default="", max_length=500)
    consistency_prompt: str = Field(default="", max_length=1000)
    consistency_prompt_en: str = ""
    consistency_prompt_en_source: str | None = Field(default=None, max_length=1000)
    aliases: list[str] = []
    tags: list[str] = []
    appearance_attrs: dict[str, str] = Field(default_factory=dict)
    prop_dimensions: PropDimensions | None = None
    # 归属范围：project = 当前项目，global = 全局资产池。
    # 写全局要管理员（routers/content.py 里判），读不要——指令 §5.3「能查看不等于能修改」。
    scope: Literal["project", "global"] = "project"
    # 弱版本闸：界面把"我看过的那一版"的令牌原样带回来（见 `asset_version`）。
    # 空＝不判，脚本与别的调用方不会因为多了这道闸就突然 409。
    # 为什么在 `AssetIn` 里：新建用不上它，但 create 与 update 共用一个入参模型
    # 是既有做法（同一个字段不留两个入口），拆两个模型反而会让 PUT 少一个字段。
    # 名字不敢叫 base_version——那个名字在本文件里已经是"产物清单摘要"了
    # （artifact review 用的 sha256），两个含义共用一个字段名是接口最难懂的那种事。
    seen_version: str = Field(default="", max_length=32)

    @field_validator("prop_dimensions", mode="before")
    @classmethod
    def validate_prop_dimensions(cls, value):
        return clean_prop_dimensions(value) if isinstance(value, dict) else value




class AssetFormSummary(BaseModel):
    """资产浏览器只需要名称和图册。避免在列表传生成参数、提示词和作业信息。"""
    id: int
    name: str
    variant_type: str
    ref_images: list[str]
    image_purposes: dict[str, str]

    @classmethod
    def from_row(cls, row) -> "AssetFormSummary":
        images = [p for p in json.loads(row["ref_images"] or "[]") if isinstance(p, str)]
        return cls(id=row["id"], name=row["name"], variant_type=row["variant_type"],
                   ref_images=images, image_purposes=_image_purposes_of(row, images))


class AssetImageSource(BaseModel):
    path: str
    variant_id: int | None
    job_id: int
    artifact_index: int | None
    model_code: str
    created_at: str


class AssetOut(BaseModel):
    image_sources: list[AssetImageSource] | None = Field(default=None, exclude_if=lambda v: v is None)
    library_forms: list[AssetFormSummary] | None = Field(default=None, exclude_if=lambda v: v is None)
    prop_dimensions: PropDimensions = Field(default_factory=PropDimensions)
    stale_derived_paths: list[str] = Field(default_factory=list)
    id: int
    project_id: int | None
    kind: str
    kind_label: str
    name: str
    summary: str
    consistency_prompt: str
    consistency_prompt_en: str
    consistency_prompt_en_source: str | None = None
    aliases: list[str] = []
    tags: list[str] = []
    appearance_attrs: dict[str, str] = {}
    ref_images: list[str]
    image_purposes: dict[str, str] = {}
    # 这里没有 status：资产那一列（0004 带来的 `draft|ready`）从来没有写入方，
    # 0023 把它从表里摘掉了。"这个资产算不算齐了"在界面上由引用数与有没有定妆图现算，
    # 留一列没人写的状态只会让人以为它有含义。
    # 详情页要摆"创建／最后修改"两个时间。第一次截图里它们是 undefined——
    # 模板用了字段而 schema 没带出来，这类错只有真渲染才会露出来
    created_at: str
    updated_at: str
    # 卡片那一格"关联 N 镜"与详情页的引用清单都靠它，列表 SQL 里一次带出，
    # 不给每个资产再跑一趟反查（N+1）
    ref_shot_count: int = 0
    # 给编辑界面的弱版本令牌（见 `asset_version`）。它不是业务字段，
    # 也不需要单独存一列：内容本身就能算出它。
    version: str = ""

    @classmethod
    def from_row(cls, row) -> "AssetOut":
        keys = row.keys()
        images = json.loads(row["ref_images"] or "[]")
        return cls(id=row["id"], project_id=row["project_id"], kind=row["kind"],
                   kind_label=ASSET_KINDS.get(row["kind"], row["kind"]),
                   name=row["name"], summary=row["summary"],
                   consistency_prompt=row["consistency_prompt"],
                   consistency_prompt_en=row["consistency_prompt_en"],
                   consistency_prompt_en_source=row["consistency_prompt_en_source"]
                   if "consistency_prompt_en_source" in keys else None,
                   aliases=json.loads(row["aliases"] or "[]") if "aliases" in keys else [],
                   tags=json.loads(row["tags"] or "[]") if "tags" in keys else [],
                   appearance_attrs=_appearance_attrs_of(row),
                   prop_dimensions=clean_prop_dimensions(json.loads(row["prop_dimensions_json"]))
                   if "prop_dimensions_json" in keys else PropDimensions(),
                   stale_derived_paths=stale_derived_paths(row, images),
                   ref_images=images, image_purposes=_image_purposes_of(row, images),
                   created_at=row["created_at"], updated_at=row["updated_at"],
                   ref_shot_count=(row["ref_shot_count"] or 0)
                   if "ref_shot_count" in keys else 0,
                   version=asset_version(row))




class AssetCoverIn(BaseModel):
    """设封面：把这条路径挪到 ref_images 的第一位。

    只收已登记在该资产下的路径，收不到别的——所以它不能用来把任意文件指成图片。
    """
    path: str = Field(min_length=1, max_length=300)




class AssetShotOut(BaseModel):
    """引用这个资产的镜头。详情页与删除保护共用这一份清单。"""
    shot_id: int
    seq: int
    summary: str
    episode_id: int
    episode_seq: int
    episode_title: str
    project_id: int
    project_name: str
    # 0034：这一镜点开了这个资产的**哪个形态**（只列属于本资产的，别的资产的形态
    # 不该出现在这条资产的引用清单里）。详情页据此说清"第 3 镜要的是她那套雨夜外套"。
    variant_names: list[str] = []


class AssetImpactOut(BaseModel):
    """资产修改影响评估响应（保留动态受影响镜头与产物分析键）。"""
    model_config = ConfigDict(extra="allow")
