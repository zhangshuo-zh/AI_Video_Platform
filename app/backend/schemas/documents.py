from typing import Literal

from pydantic import BaseModel, Field

from .enums import DOC_KINDS, DocAiOperation, DocKind, DocStatus
from .jobs import JobEstimateIn


class DocumentIn(BaseModel):
    kind: DocKind
    title: str = Field(min_length=1, max_length=80)
    # 可空：全项目共用的一份（总纲、人物小传）不属于任何一集（数据字典 §6.1）
    episode_id: int | None = None
    # 首版正文可以为空——"先立个标题占位，晚上再写"是真实用法。
    # 上限不在这里按字符数卡，统一由 config.DOC_MAX_BYTES 按字节判：
    # 两处各写一个数，迟早分叉。
    content: str = ""
    summary: str = Field(default="", max_length=1000)
    outro: str = Field(default="", max_length=500)




class DocumentUpdateIn(BaseModel):
    """改元数据：标题与挂靠的分集。**不含路径**（改名不挪文件，见仓储层注释）。"""
    title: str = Field(min_length=1, max_length=80)
    episode_id: int | None = None
    summary: str | None = Field(default=None, max_length=1000)
    outro: str | None = Field(default=None, max_length=500)




class DocumentBriefIn(BaseModel, extra="forbid"):
    """只保存简介和引子，基于打开编辑框时看到的两项原值。"""
    summary: str = Field(max_length=1000)
    outro: str = Field(max_length=500)
    base_summary: str = Field(max_length=1000)
    base_outro: str = Field(max_length=500)


class DocStatusIn(BaseModel):
    status: DocStatus




class DocContentIn(BaseModel):
    """保存正文。`expected_version` 必填——

    没有它就没法判断"你看到的和现在盘上的是不是同一份"，
    而"第二个编辑者不会静默覆盖"是 W05 的验收项。
    所以不提供"不传就当没冲突"这条便道。
    """
    content: str
    expected_version: str = Field(min_length=1, max_length=120)




class DocumentOut(BaseModel):
    id: int
    project_id: int
    episode_id: int | None
    episode_seq: int = 0
    episode_title: str = ""
    kind: str
    kind_label: str
    title: str
    summary: str = ""
    outro: str = ""
    # 相对路径回给前端只为"看得懂"（编辑器标题栏、备份说明），
    # 所有读写都按 id 走，前端传路径进来的接口一个都没有。
    rel_path: str
    status: str
    git_commit: str | None
    created_at: str
    updated_at: str
    # 锁的三列合起来回答界面上那一句"现在谁在改"。NULL＝没人在改（或已过期）
    lock_holder_id: int | None = None
    lock_holder_name: str = ""
    lock_expires_at: str = ""

    @classmethod
    def from_row(cls, row) -> "DocumentOut":
        keys = row.keys()
        return cls(
            id=row["id"], project_id=row["project_id"], episode_id=row["episode_id"],
            episode_seq=row["episode_seq"] if "episode_seq" in keys else 0,
            episode_title=row["episode_title"] if "episode_title" in keys else "",
            kind=row["kind"], kind_label=DOC_KINDS.get(row["kind"], row["kind"]),
            title=row["title"],
            summary=(row["summary"] or "") if "summary" in keys else "",
            outro=(row["outro"] or "") if "outro" in keys else "",
            rel_path=row["rel_path"], status=row["status"],
            git_commit=row["git_commit"],
            created_at=row["created_at"], updated_at=row["updated_at"],
            lock_holder_id=row["holder_user_id"] if "holder_user_id" in keys else None,
            lock_holder_name=(row["holder_name"] or "") if "holder_name" in keys else "",
            lock_expires_at=(row["expires_at"] or "") if "expires_at" in keys else "",
        )




class DocContentOut(BaseModel):
    """一次正文读取。`version` 就是下一次保存要带回去的 expected_version。"""
    id: int
    title: str
    content: str
    version: str
    git_commit: str | None
    lock_holder_id: int | None = None
    lock_holder_name: str = ""
    lock_expires_at: str = ""




class DocAiOptionsOut(BaseModel):
    """AI 操作弹窗的计价与路由：provider/模型/计价单位/单价/预计量/健康。

    单价来自 adapter 清单的官方价，不由前端决定；数量按正文范围字数 + 参考上下文字数 + 输出上限
    估算，前端只负责显示与让用户勾确认。
    """
    operation: str
    operation_label: str
    execution_mode: str = "cloud"
    provider: str
    model: str
    unit: str
    unit_price_micros: int
    currency: str
    source: str
    max_tokens: int
    chars: int
    context_chars: int = 0
    context_summary: str = ""
    estimated_quantity: float
    # 这个数量有多可信（2026-11-10，F11）。`estimate_kind` 目前只有一个取值
    # `approximate`——它存在是为了让"这是估算"成为**接口事实**而不是前端措辞，
    # 哪天有了真实分词就能改成 `exact` 而不动前端。`estimate_note` 是给人看的那句。
    estimate_kind: str = "approximate"
    estimate_note: str = ""
    health_state: str
    health_detail: str
    hint: str
    # 项目当前可见资产总数（自有＋全局）：无论是否勾选 include_assets 都返回，
    # 弹窗在勾选之前就能显示「可带入 N 项资产」。
    asset_count: int = 0
    # 模型仓库里全部文本模型的选型卡片（清单＋报价＋健康），is_default 标出默认轨。
    available_models: list[dict] = Field(default_factory=list)
    # 精细点选清单：本集已关联优先、本项目自有优先的有序可见资产，
    # 每项含 id/kind/kind_label/name/is_linked，前端照单渲染勾选框。
    available_assets: list[dict] = Field(default_factory=list)
    # 当前项目已启用的默认画风词缀数量：prompt 模式下前端据此判断
    # 要不要展示「默认画风」小勾选（为 0 就没有可勾的东西）。
    default_affix_count: int = 0




class _TextSubmission(BaseModel):
    # 未升级的调用方可省略。重试复用同一标识，主动重做则换新。
    idempotency_key: str | None = Field(default=None, max_length=120,
                                        pattern=r"^[A-Za-z0-9._:-]+$")


class DocAiSubmitIn(_TextSubmission):
    """提交一次文档 AI 操作。

    `start/end` 是前端选区偏移，`selection_text` 用来做第二重校验；
    服务端仍以盘上正文为准重新切片。金额必须带确认单与勾选——文本也是云端。
    """
    operation: DocAiOperation
    instruction: str = Field(default="", max_length=2000)
    scope: Literal["document", "selection"] = "document"
    start: int = Field(default=0, ge=0, le=2_000_000)
    end: int = Field(default=0, ge=0, le=2_000_000)
    selection_text: str = Field(default="", max_length=40000)
    include_assets: bool = False
    # 精细点选：None＝沿用 include_assets=True/False 的老语义；
    # 给了列表（含空列表）就只带选中的资产，空列表＝一项都不带。
    asset_ids: list[int] | None = Field(default=None, max_length=50)
    ref_doc_ids: list[int] = Field(default_factory=list, max_length=2)
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False
    # 按次选型：覆盖默认文本轨。必须成对给，只给一半视为参数错误（422），
    # 不偷偷回落默认轨——选的是哪一档，提交、计价与落库就认哪一档。
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)




class DocAiJobOut(BaseModel):
    job_id: int
    status: str
    status_label: str
    operation: str
    operation_label: str
    apply_mode: str
    base_version: str
    selection_start: int
    selection_end: int
    provider_code: str
    model_code: str
    error_code: str | None = None
    error_message: str | None = None




class DocAiPreviewOut(BaseModel):
    """AI 作业的预览。diff 是“盘上正文 → 应用后正文”的统一 diff。"""
    job_id: int
    status: str
    status_label: str
    operation: str
    operation_label: str
    apply_mode: str
    base_version: str
    current_version: str
    can_apply: bool
    conflict: bool
    diff: str = ""
    content: str = ""
    base_chars: int = 0
    result_chars: int = 0
    applied_chars: int = 0
    note: str = ""
    error_code: str | None = None
    error_message: str | None = None




class DocSaveOut(BaseModel):
    """保存结果。`changed=false` 表示写的和盘上那份一模一样，没有产生新提交。

    `updated_at` 一起回：保存成功后界面上那行"当前提交 / 改动"要当场换掉。
    只改提交号不改时间的话，刚存完一屏还写着旧的改动时间，看着像没存上。
    """
    id: int
    version: str
    git_commit: str | None
    changed: bool
    updated_at: str




class DocAiApplyIn(BaseModel):
    """应用 AI 结果的模式：原地写回，或把剧本化结果另存为新剧本。"""
    mode: Literal["inplace", "save_as_script"] = "inplace"
    title: str = Field(default="", max_length=80)


class DocAiApplyOut(DocSaveOut):
    """应用 AI 结果后回的和保存同一份字段，另带来源作业、操作与目标文档。"""
    job_id: int
    operation: str
    operation_label: str
    apply_target: str = "inplace"
    created_doc_id: int | None = None
    created_doc_kind: str | None = None
    created_doc_title: str | None = None




class ProjectDraftOptionsOut(BaseModel):
    """项目级 AI 起草弹窗的计价、路由、资产与可带入上下文。"""
    execution_mode: str = "cloud"
    provider: str
    model: str
    unit: str
    unit_price_micros: int
    currency: str
    source: str
    max_tokens: int
    context_chars: int = 0
    context_summary: str = ""
    estimated_quantity: float
    estimate_kind: str = "approximate"
    estimate_note: str = ""
    health_state: str
    health_detail: str
    asset_count: int = 0
    available_models: list[dict] = Field(default_factory=list)
    available_assets: list[dict] = Field(default_factory=list)
    default_affix_count: int = 0


class ProjectDraftSubmitIn(_TextSubmission):
    """提交一次项目级 AI 起草。结果先预览，满意后再由用户另存为文档。"""
    episode_id: int | None = None
    kind: DocKind = "novel"
    instruction: str = Field(default="", max_length=2000)
    structure_mode: str = Field(default="", max_length=200)
    ending_mode: str = Field(default="", max_length=200)
    include_assets: bool = False
    asset_ids: list[int] | None = Field(default=None, max_length=50)
    ref_doc_ids: list[int] = Field(default_factory=list, max_length=2)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False


class ProjectDraftPreviewOut(BaseModel):
    """项目级 AI 起草作业的状态与结构化预览；未保存前不会新增 document 行。"""
    job_id: int
    status: str
    status_label: str
    error_message: str | None = None
    ready: bool = False
    title: str = ""
    alt_titles: list[str] = Field(default_factory=list)
    summary: str = ""
    content: str = ""
    outro: str = ""
    raw_text: str = ""
    note: str = ""


class ProjectSummaryOptionsOut(BaseModel):
    """项目故事简介提炼弹窗的计价、路由与健康状态。"""
    execution_mode: str = "cloud"
    provider: str
    model: str
    unit: str
    unit_price_micros: int
    currency: str
    source: str
    max_tokens: int
    chars: int
    estimated_quantity: float
    estimate_kind: str = "approximate"
    estimate_note: str = ""
    health_state: str
    health_detail: str


class ProjectSummarySubmitIn(_TextSubmission):
    """提交一次项目故事简介提炼。"""
    title: str = Field(default="", max_length=120)
    content: str = Field(..., min_length=1, max_length=120000)
    estimate: JobEstimateIn | None = None
    user_confirmed_cloud: bool = False


class ProjectSummaryPreviewOut(BaseModel):
    """项目故事简介提炼作业的状态与清洗后的简介。"""
    job_id: int
    status: str
    status_label: str
    error_message: str | None = None
    ready: bool = False
    summary: str = ""


class DocVersionOut(BaseModel):
    commit: str
    author: str
    at: str
    subject: str




class DocDiffOut(BaseModel):
    commit: str
    diff: str




class DocLockOut(BaseModel):
    """拿锁/看锁的结果。`state`：acquired 抢到 / renewed 续期 / held 别人拿着。"""
    doc_id: int
    state: str
    holder_user_id: int | None = None
    holder_name: str = ""
    expires_at: str = ""
