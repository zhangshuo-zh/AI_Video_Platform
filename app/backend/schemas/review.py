from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ---------- 审核中心（W14） ----------

class ReviewSignIn(BaseModel):
    """按锚点签字。`anchor` 来自 gate 报告，同一版同一锚点改判会替换。"""
    # 文档签字必传所见正文版本；产物与 Agent 的既有调用可省略。
    base_version: str = Field(default="", max_length=100)
    anchor: str = Field(min_length=1, max_length=40)
    decision: Literal["approved", "rejected", "returned"]
    note: str = Field(default="", max_length=500)




class ReviewCheckItemIn(BaseModel):
    """人工清单里的一项结论。`code` 必须属于这一类能力的清单，服务端按 `reviewkit` 校验。"""
    code: str = Field(min_length=1, max_length=60)
    state: Literal["pass", "issue", "na"]
    note: str = Field(default="", max_length=300)




class ReviewCheckIn(BaseModel):
    """保存人工清单结论。一次最多 20 项（清单本身只有 4—5 项，多出来就是异常调用）。"""
    items: list[ReviewCheckItemIn] = Field(default_factory=list, max_length=20)
    base_version: str = Field(default="", max_length=100)




class ReviewBatchItemIn(BaseModel):
    job_id: int
    base_version: str = Field(default="", max_length=100)
    # 默认签整条作业的产物清单；一件一件签走原来的单条接口
    anchor: str = Field(default="artifact", min_length=1, max_length=40)
    # 按待签范围勾选时只能首次签字。手动逐条选中仍可明确改判。
    pending_only: bool = False




class ReviewBatchIn(BaseModel):
    """批量签字。

    `decision` 是**整批同一个结论**——批量通过与批量驳回是两种动作，
    混在一张表里传不同结论会让人数不清自己签了什么。
    上限 50：一次点几十条是真实需求（一镜一条），但更大批量该走产线的审核节点，
    而不是在审核中心一口气改 500 条。
    """
    items: list[ReviewBatchItemIn] = Field(min_length=1, max_length=50)
    decision: Literal["approved", "rejected", "returned"]
    note: str = Field(default="", max_length=500)




class ReviewGateOut(BaseModel):
    id: int | None = None
    project_id: int
    doc_id: int
    doc_title: str
    base_version: str
    current_version: str = ""
    stale: bool = False
    status: str
    status_label: str
    findings: list[dict] = []
    summary: dict = {}
    counts: dict = {}
    signatures: list[dict] = []
    can_sign: bool = False
    created_by_name: str = ""
    created_at: str = ""




class ReviewQueueItem(BaseModel):
    map_pending: bool
    doc_id: int
    doc_title: str
    doc_kind: str
    kind_label: str
    episode_id: int | None = None
    episode_title: str = ""
    doc_status: str
    current_version: str
    gate_status: str = "none"
    gate_status_label: str = "未校验"
    gate_at: str = ""
    findings: int = 0
    errors: int = 0
    warnings: int = 0
    signed: int = 0
    approved: int = 0
    rejected: int = 0
    returned: int = 0
    stale: bool = False


class JobChecklistOut(BaseModel):
    """作业审核清单响应（自动项 + 人工项 + 可签字判据）。"""
    model_config = ConfigDict(extra="allow")


class JobReviewBatchOut(BaseModel):
    """批量签字汇总响应。"""
    model_config = ConfigDict(extra="allow")


class AgentActionQueueOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    items: list[Any] = Field(default_factory=list)
    target_kind: str = ""
    anchor: str = ""
    note: str = ""


class AgentStepReviewOut(BaseModel):
    """智能体动作步骤审核视图与签字回执。"""
    model_config = ConfigDict(extra="allow")


class ReviewIssueIn(BaseModel):
    """画面批注需要可见位置，其余批注只用时间。时间按毫秒，静帧从 0 开始。"""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True, allow_inf_nan=False)
    base_version: str = Field(pattern="^[a-f0-9]{16}$")
    artifact_index: int = Field(ge=0, le=2**31-1)
    start_ms: int = Field(ge=0, le=2**53-1)
    end_ms: int | None = Field(default=None, gt=0, le=2**53-1)
    subject: Literal["picture", "sound", "sync", "timing"] = "picture"
    mix_revision: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    x: float | None = Field(default=None, ge=0, le=1)
    y: float | None = Field(default=None, ge=0, le=1)
    note: str = Field(min_length=1, max_length=500)
    assignee_id: int | None = Field(default=None, gt=0, le=2**53-1)
    source_issue_id: int | None = Field(default=None, gt=0, le=2**53-1)

    @model_validator(mode="after")
    def check_marker(self):
        if self.subject == "picture":
            if self.x is None or self.y is None:
                raise ValueError("画面问题需要标明位置")
        elif self.x is not None or self.y is not None:
            raise ValueError("时间批注无需画面坐标")
        if self.mix_revision is not None and self.subject not in ("sound", "sync"):
            raise ValueError("仅声音或音画同步问题可关联工作混音")
        return self


class ReviewIssueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(gt=0, le=2**53-1)
    action: Literal["assign", "resolve", "reopen", "dispatch", "cancel_dispatch", "verify"]
    assignee_id: int | None = Field(default=None, gt=0, le=2**53-1)
    shot_ids: list[Annotated[int, Field(gt=0, le=2**53-1)]] | None = Field(default=None, min_length=1)
    verification_job_id: int | None = Field(default=None, gt=0, le=2**53-1)
    verification_base_version: str | None = Field(default=None, pattern="^[a-f0-9]{16}$")


class ReviewIssueOut(ReviewIssueIn):
    id: int
    job_id: int
    revision: int
    current: bool
    created_at: str
    created_by: int | None
    creator: str | None
    assignee: str | None
    resolved_at: str | None
    resolved_by: int | None
    resolver: str | None
    dispatched: bool = False
    verified_job_id: int | None = None


class ReviewIssuesOut(BaseModel):
    base_version: str
    items: list[ReviewIssueOut]
    source: list[ReviewIssueOut]
    assignees: dict[int, str]


class ReviewWorkMedia(BaseModel):
    job_id: int
    artifact_index: int
    base_version: str


class ReviewWorkCandidate(ReviewWorkMedia):
    approved: bool
    decision: str | None


class ReviewWorkTarget(BaseModel):
    shot_id: int
    seq: int
    job_id: int | None
    artifact_index: int | None
    capability: Literal["image", "video"]
    summary: str
    suggested: bool
    available: bool
    candidate: ReviewWorkCandidate | None


class ReviewWorkVerification(ReviewWorkMedia):
    composition_id: int | None
    composition_version: int | None


class ReviewWorkItem(BaseModel):
    issue: ReviewIssueOut
    composition_id: int | None
    composition_version: int | None
    targets: list[ReviewWorkTarget]
    dispatched: bool
    verification: ReviewWorkVerification | None
    verified_job_id: int | None


class ReviewWorkOut(BaseModel):
    project_id: int
    episode_id: int
    items: list[ReviewWorkItem]
