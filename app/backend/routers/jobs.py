"""生成中心的 Job 接口（W07）：入队、查看、取消、重试、日志、产物。

POST 只做校验与落库，202 立刻返回——真正的执行在独立的 `worker.py` 进程里。
这条边界是规格 02 §7.2 的原话：请求接口不得等待模型跑完。
"""
import mimetypes
import socket
import sqlite3
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status as http_status
from fastapi import File, Form, UploadFile
from fastapi.responses import FileResponse
from image_previews import thumbnail_response

import access
from job_media import is_composition, is_splice
import pilots
import error_catalog
import job_state
import jobfiles
import services
from log import get_logger
from deps import require_permission, require_user
from models import (CAPABILITIES, JOB_STATUSES,
                    JobDiagnosisOut,
                    JobRetryBatchIn, JobRetryBatchOut,
                    CostSummaryOut, JobArtifactOut, JobAttentionIn,
                    JobDetailOut, JobLogOut, JobOut, JobReconcileIn, JobRetryPreviewOut,
                    JobSubmitIn, WorkerStatusOut,
                    WorkerLimitIn, WorkerLimitOut,
                    WorkerProcessOut, WorkerStartIn, WorkerStopIn,
                    WorkerDaemonIn, WorkerDaemonOut,
                    NotificationInboxOut, NotificationReadIn, NotificationReadOut)
from repositories.content import episodes
from repositories.jobs import jobs, retry_reason
from repositories.jobs_parts.recovery import RecoveryFilter
from repositories.jobs_parts.common import JobStateConflict as RetryConflict
from repositories.access_scope import user_project_ids
from repositories.projects import projects

from services.jobs_pkg.views import JobFilters as JobFilters
from services.jobs_pkg import views
from services.jobs_pkg.admission import JobReplayConflict, checked_replay
from services.jobs_pkg.media_import import import_shot_media
from schemas.jobs import JobComfyWorkflowOut
from schemas.segment_rework import SegmentSource


router = APIRouter(prefix="/api", tags=["jobs"])


def _load(job_id: int, user, need: str = "read"):
    """取作业并做项目归属那一道门；看不见就是 404，不泄露存在。"""
    row = jobs.get(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    access.ensure(user, row["project_id"], need)
    return row


def _check_links(payload: JobSubmitIn) -> None:
    """集与镜头必须真的属于这个项目；两者同时给时必须互相对得上。"""
    try:
        services.verify_job_links(payload.project_id, payload.episode_id, payload.shot_id)
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ShotMediaOut(BaseModel):
    job_id: int
    capability: Literal["image", "video"]
    reused: bool = False


@router.post("/shots/{shot_id}/media", response_model=ShotMediaOut,
             status_code=http_status.HTTP_201_CREATED)
def upload_shot_media(shot_id: int, file: UploadFile = File(...), expected_revision: int = Form(..., gt=0),
                      request_key: str | None = Form(None, min_length=1, max_length=80),
                      expected_seq: int | None = Form(None, gt=0),
                      expected_episode_id: int | None = Form(None, gt=0),
                      expected_episode_seq: int | None = Form(None, gt=0),
                      user=Depends(require_permission("job:submit"))) -> dict:
    """登记本地关键帧或镜头视频。批量导入视频时须同时传入分集 ID、集号和镜号，重复内容沿用原版本。"""
    return import_shot_media(shot_id, file, expected_revision, request_key, user,
                             expected_seq=expected_seq, expected_episode_id=expected_episode_id,
                             expected_episode_seq=expected_episode_seq)


@router.post("/jobs", response_model=JobOut, status_code=http_status.HTTP_202_ACCEPTED)
def create_job(payload: JobSubmitIn, response: Response,
               user=Depends(require_permission("job:submit"))) -> JobOut:
    access.ensure(user, payload.project_id, "read")
    _check_links(payload)

    # 幂等：同一个 key 再来一次，返回已有那条，不重复执行、也不重复扣费。
    # 已经被别的项目占用时只回一句"被占用"，不把那条作业的内容带出来。
    try:
        if payload.idempotency_key:
            existing = jobs.by_key(payload.idempotency_key)
            if existing is not None:
                row = checked_replay(payload, existing)
                response.status_code = http_status.HTTP_200_OK
                return JobOut.from_row(row)
        row = services.submit_job(payload, user["id"])
    except JobReplayConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JobOut.from_row(row)


def _visible_ids(user, project_id: int | None, active_only: bool = False) -> list[int] | None:
    """None＝管理员看全部；列表＝只看这些项目。看不见的项目回 404。"""
    if project_id is not None:
        project = access.ensure(user, project_id, "read")
        if active_only and project["status"] != "active":
            return []
        return [project_id]
    if active_only:
        return projects.active_subset(None, user["id"], access.is_manager(user))
    if access.is_manager(user):
        return None
    # 队列、成本账和通知只需要授权项目 ID，无需重复聚合项目列表的资产、文档和费用。
    return sorted(user_project_ids(user["id"]))


def _statuses(raw: str | None) -> list[str]:
    """status 允许逗号分隔：生成中心的"进行中"就是三个状态一起看。
    单值照旧；不认识的值直接 422，不悄悄忽略。"""
    wanted = [s.strip() for s in (raw or "").split(",") if s.strip()]
    for value in wanted:
        if value not in JOB_STATUSES:
            raise HTTPException(status_code=422, detail=f"不认识的状态：{value}")
    return wanted


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(response: Response,
              project_id: int | None = None, episode_id: int | None = None,
              shot_id: int | None = None, status: str | None = None,
              capability: str | None = None, execution_mode: str | None = None,
              q: str | None = None, limit: int = Query(100, ge=1),
              before_id: int | None = None,
              offset: int = Query(0, ge=0),
              hide_superseded: bool = False,
              orphan_only: bool = False,
              active_only: bool = False,
              recovery: RecoveryFilter | None = None,
              user=Depends(require_permission("job:read"))) -> list[JobOut]:
    """队列列表。episode_id／shot_id 是给创作中心分镜表用的窄筛选。

    传了集或镜就先按它们绕回项目判可见性（看不见回 404，不泄露存在），
    再与 project_id 合并成同一个范围。前端一集只打一次，按 shot_id 分组，
    不为一镜一行各发一条请求。

    active_only 仅列可见在产项目，与首页工作台同范围，排除已归档与无主作业。

    翻页（`before_id`）与总量（`X-Total-Count`）是为了解决一个**安静说谎**：
    队列原来写死 limit 100，作业一多，超出的部分不是「没显示」而是「压根没取」，
    而界面上那格数字会停在 100，看着像「总共就这些」。现在：
      * `before_id` = 上一页最后一行的 id，只回比它更早的行（队列本来就是 id 倒序）；
      * 响应头 `X-Total-Count` = 与当前筛选**同口径**的总数，用作真分母。
    用游标不用 offset：队列 3 秒轮询一次、期间不断入队，offset 会让新行把整页
    往下挤，翻第二页时第一页末尾那几条会重复出现。
    """
    if capability and capability not in CAPABILITIES:
        raise HTTPException(status_code=422, detail=f"不认识的能力：{capability}")
    if execution_mode and execution_mode not in ("local", "cloud"):
        raise HTTPException(status_code=422, detail=f"不认识的执行方式：{execution_mode}")
    if orphan_only:
        if not access.is_manager(user):
            raise HTTPException(status_code=403, detail="仅管理员可查看无主作业")
        if active_only or any(x is not None for x in (project_id, episode_id, shot_id)):
            raise HTTPException(status_code=422, detail="无主作业不能与项目、分集或镜头同时筛选")
    scope = project_id
    if episode_id is not None:
        row = access.ensure_by("episode", episode_id, user, "read", "创作单元")
        if scope is not None and row["id"] != scope:
            raise HTTPException(status_code=404, detail="创作单元不存在")
        scope = row["id"]
    if shot_id is not None:
        row = access.ensure_by("shot", shot_id, user, "read", "镜头")
        if scope is not None and row["id"] != scope:
            raise HTTPException(status_code=404, detail="镜头不存在")
        scope = row["id"]
    wanted = _statuses(status)
    ids = _visible_ids(user, scope, active_only)
    kw: JobFilters = dict(capability=capability, statuses=wanted, orphan_only=orphan_only,
              execution_mode=execution_mode,
              keyword=(q or "").strip()[:200] or None,
              episode_id=episode_id, shot_id=shot_id)
    rows, total = services.job_page(ids, kw, limit, before_id, offset,
                                    hide_superseded=hide_superseded, recovery=recovery)
    response.headers["X-Total-Count"] = str(total)
    # 跨端口取不到这个头，除非显式放行；前端同源部署时不受影响，
    # 但本地 5173 调 8000 的开发形态要靠它才能读到分母。
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"
    return [JobOut.from_row(r) for r in rows]


@router.get("/jobs/costs", response_model=CostSummaryOut)
def job_costs(project_id: int | None = None, active_only: bool = False,
              user=Depends(require_permission("job:read"))) -> CostSummaryOut:
    """成本账：Job 的聚合，唯一的读法。多币种分桶，绝不跨币种相加。

    只汇总 known / pending_reconciliation；not_billable 是本地作业与
    "排队中取消、一次都没调用供应商"的作业。本地机时另算一块。
    """
    return services.job_cost_summary(_visible_ids(user, project_id, active_only))


@router.get("/jobs/{job_id}", response_model=JobDetailOut)
def job_detail(job_id: int, request: Request, user=Depends(require_permission("job:read"))) -> JobDetailOut:
    job = _load(job_id, user)
    detail = JobDetailOut(**services.job_detail_view(job))
    if job["segment_source_json"]:
        detail.segment_source = SegmentSource.model_validate_json(job["segment_source_json"])
    if job["rework_issue_id"] and "review:read" in request.state.permissions and pilots.enabled("review_issues"):
        detail.rework_issue_id = job["rework_issue_id"]
        detail.rework_issue_revision = job["rework_issue_revision"]
    return detail


@router.get("/jobs/{job_id}/comfyui-workflow", response_model=JobComfyWorkflowOut)
def get_job_comfyui_workflow(job_id: int,
                             user=Depends(require_permission("job:read"))) -> dict:
    return views.job_comfyui_workflow(_load(job_id, user, "read"))


@router.get("/jobs/{job_id}/diagnosis", response_model=JobDiagnosisOut)
def job_diagnosis(job_id: int, user=Depends(require_permission("job:read"))) -> dict:
    """任务书 §14 的异常恢复目录落在这一条作业上：一份形状固定的诊断。

    为什么不塞进 `JobDetailOut`：详情列表每次都要带 `error_code` 与原话，
    但那七项解释只在人点开"为什么失败、能不能重试"时才用得上。
    分开之后队列页不会被几十段文案撑大响应，而界面要点开才付这份钱。
    """
    return error_catalog.for_job(_load(job_id, user))


@router.get("/jobs/{job_id}/retry-preview", response_model=JobRetryPreviewOut)
def retry_preview(job_id: int,
                  user=Depends(require_permission("job:submit"))) -> JobRetryPreviewOut:
    """重试前那一屏。它不创建任何东西，只回答"会继承什么、可能再花多少"。"""
    _load(job_id, user)
    try:
        return JobRetryPreviewOut(**services.retry_preview(job_id))
    except services.JobMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/reconcile", response_model=JobDetailOut)
def reconcile_job(job_id: int, payload: JobReconcileIn,
                  user=Depends(require_permission("job:submit"))) -> JobDetailOut:
    """人工核对一条待核对的云端作业。不重新提交、不改提示词与参数快照。"""
    _load(job_id, user, "write")
    try:
        result = services.reconcile_job(job_id, payload, user)
    except services.JobMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except services.JobStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JobDetailOut(**services.job_detail_view(result["job"]))


@router.post("/jobs/{job_id}/attention", response_model=JobDetailOut)
def mark_attention(job_id: int, payload: JobAttentionIn,
                   user=Depends(require_permission("job:submit"))) -> JobDetailOut:
    """把一条云端作业显式送进"待核对"。

    为什么需要这个入口：供应商回执说成功、产物却打不开时，落 failed 的默认建议是重试，
    而那笔钱可能已经花了。让人先把它挂起来核对，比让系统替人决定更安全。
    """
    _load(job_id, user, "write")
    try:
        result = services.mark_job_attention(job_id, payload.reason, user)
    except services.JobMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except services.JobStateConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JobDetailOut(**services.job_detail_view(result["job"]))


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: int, user=Depends(require_permission("job:cancel"))) -> JobOut:
    row = _load(job_id, user)
    # 能不能取消只看状态机那张表：原来这里另抄了一份 JOB_FINISHED。
    if not job_state.can("cancel", row["status"]):
        raise HTTPException(status_code=409, detail="这条作业已经结束，不能再取消")
    updated = jobs.request_cancel(job_id)
    return JobOut.from_row(updated)


@router.post("/jobs/{job_id}/retry", response_model=JobOut,
             status_code=http_status.HTTP_202_ACCEPTED)
def retry_job(job_id: int, confirm_uncertain: bool = False,
              user=Depends(require_permission("job:submit"))) -> JobOut:
    row = _load(job_id, user)
    if row["provider_code"] == "lora-sample":
        raise HTTPException(status_code=409, detail="请在训练中心退回旧候选，再按最新诊断补图")
    if row["provider_code"] in ("sd-scripts", "lora-compare"):
        access.recheck_permission(user["id"], "system:config")
        access.ensure(user, row["project_id"], "write")
    if is_splice(row) or is_composition(row):
        access.ensure(user, row["project_id"], "write")
    reason = retry_reason(row)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    # 新行复制参数快照，原行的日志/耗时/错误一个字段都不动
    try:
        if is_composition(row):
            from composition.service import retry_composition
            return JobOut.from_row(retry_composition(row, user["id"]))
        return JobOut.from_row(jobs.retry(row, user["id"], confirm_uncertain=confirm_uncertain))
    except RetryConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/projects/{project_id}/jobs/retry-unavailable")
def retry_unavailable_jobs(project_id: int, limit: int | None = Body(None, embed=True),
                           user=Depends(require_permission("job:submit"))) -> dict:
    access.ensure(user, project_id, "write")
    try:
        return services.retry_unavailable_jobs(project_id, user_id=user["id"], limit=limit)
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/jobs/retry-failed")
def retry_failed_jobs(project_id: int,
                      capability: str | None = Body(None, embed=True),
                      limit: int | None = Body(None, embed=True),
                      job_ids: list[int] | None = Body(None, embed=True),
                      user=Depends(require_permission("job:submit"))) -> dict:
    access.ensure(user, project_id, "write")
    try:
        return services.retry_failed_jobs(
            project_id, user_id=user["id"], capability=capability or None,
            limit=limit, job_ids=job_ids)
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/jobs/retry-batch", response_model=JobRetryBatchOut)
def jobs_retry_batch(payload: JobRetryBatchIn,
                     user=Depends(require_permission("job:submit"))) -> dict:
    """把这一集里卡住的镜头一次重投（任务书 §15 的 P2「批量制作」）。

    路由这一层只做两件事：**归属判断**（看不见就是 404，与单条重试同一道门）
    与把参数交给服务层。规则不在这里——`services.job_retry_batch()` 与单条
    重试走的是同一个 `jobs.retry()`，批量不是第二条写口子。
    """
    ep = episodes.get(payload.episode_id)
    if ep is None:
        raise HTTPException(status_code=404, detail="这一集不存在")
    access.ensure(user, ep["project_id"], "write")
    try:
        return services.job_retry_batch(
            int(ep["project_id"]), payload.episode_id, user_id=user["id"],
            capability=payload.capability, limit=payload.limit)
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/jobs/{job_id}/logs", response_model=JobLogOut)
def job_logs(job_id: int, user=Depends(require_permission("job:read"))) -> JobLogOut:
    row = _load(job_id, user)
    stat = jobfiles.stat_log(row["log_path"])
    from worker_supervisor import public_message

    text = public_message(jobfiles.read_log(row["log_path"]), max_len=32768)
    path = row["log_path"]
    if path and (path.startswith(("/", "\\")) or ":" in path or ".." in path):
        path = None
    return JobLogOut(path=path, text=text, **stat)


@router.get("/jobs/{job_id}/artifacts", response_model=list[JobArtifactOut])
def job_artifacts(job_id: int,
                  user=Depends(require_permission("job:read"))) -> list[JobArtifactOut]:
    row = _load(job_id, user)
    return [JobArtifactOut(**item) for item in jobfiles.artifacts(row["result_paths_json"])]


@router.get("/jobs/{job_id}/artifacts/{index}")
def job_artifact_file(job_id: int, index: int, request: Request, thumb: bool = False,
                      user=Depends(require_permission("job:read"))):
    """取一件产物。路径在库里只是相对写法，读之前再比对一次真实边界；
    越界或已不在都回 404，不泄露文件系统结构。"""
    row = _load(job_id, user)
    target = jobfiles.artifact_at(row["result_paths_json"], index)
    if target is None:
        raise HTTPException(status_code=404, detail="产物不存在或已清理")
    media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if thumb and media in {"image/png", "image/jpeg", "image/webp"}:
        return thumbnail_response(target, request)
    return FileResponse(target, media_type=media, filename=target.name)


@router.get("/worker/status", response_model=WorkerStatusOut)
def worker_status(request: Request, user=Depends(require_user)) -> WorkerStatusOut:
    """顶栏那个小圆点用的。任何登录者都能看在线状态与队列长度；
    作业内容仍要 job:read + 项目归属。

    P0 起这里还回 alerts：队列停滞、租约过期、运行超时、待核对——
    这些都不改任何作业状态，只是把"没人干活"和"刚入队"分开说。
    """
    can_read_jobs = "job:read" in request.state.permissions
    return WorkerStatusOut(**services.worker_status(user, can_read_jobs=can_read_jobs))


@router.get("/worker/concurrency", response_model=WorkerLimitOut)
def get_worker_concurrency(user=Depends(require_user)) -> WorkerLimitOut:
    """并发上限的现值与这台机器的承载评估。

    任何登录者都能看：这不是项目内容，是"这台机器能跑几条"的客观状态，
    与队列长度同一性质。改它才要 `system:config`（见下面的 PUT）。
    """
    return WorkerLimitOut(**services.concurrency_now())


@router.put("/worker/concurrency", response_model=WorkerLimitOut)
def put_worker_concurrency(payload: WorkerLimitIn,
                           user=Depends(require_permission("system:config"))
                           ) -> WorkerLimitOut:
    """改并发上限。危险档（估算撑破本机内存）不勾 `acknowledge_risk` 会被 400 挡下。

    为什么要权限点：并发上限是整台机器的资源闸，不是某个项目的设置。
    沿用 `system:config`——不新开权限点（与模型中心同一条理由）。

    400 而不是 422：这不是"参数格式不对"，是**参数合法但后果危险**。
    界面靠这个状态码 + 那句话决定要不要弹「仍要保存吗」，
    与格式错误（422）分开，才不会把"填错了"和"你确定吗"混成一套处置。
    """
    try:
        return WorkerLimitOut(**services.set_concurrency(payload, user))
    except services.JobInvalid as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- worker 进程启停（0048） ----------
# 三个接口，权限都走 system:config：启停进程是整台机器的操作，
# 与并发上限同一性质。不新开权限点（18 个权限点保持原样，与 0047 同一条理由）。
#
# **这不是守护进程**：没有自动拉起、没有崩溃重启。按钮存在只为省掉"开终端敲命令"，
# 界面必须把这句话写出来——详见 `worker_supervisor` 模块头。

def _process_out(state: dict, *, last_action: str = "", nodes: list[dict] | None = None,
                 include_log: bool = True) -> WorkerProcessOut:
    import worker_supervisor as sup
    from services.jobs_pkg.monitor import process_observation
    tail: dict = sup.public_log_tail() if include_log else {"lines": [], "size": 0, "mtime": None, "status": "missing"}
    return WorkerProcessOut(**state, **process_observation(state, nodes=nodes),
                            log_path=sup.public_log_path(), last_action=last_action,
                            log_tail=tail["lines"], log_size=tail["size"],
                            log_mtime=tail["mtime"], log_status=tail["status"])


class WorkerOverviewRow(BaseModel):
    row_key: str
    worker_id: str | None = None
    host: str
    pid: int
    online: bool
    ownership: Literal["managed", "local_external", "remote", "unknown"]
    heartbeat_state: Literal["online", "offline", "missing"]
    can_stop: bool
    current_job_id: int | None = None
    heartbeat_at: str | None = None
    age_seconds: int | None = None
    resources: dict = Field(default_factory=dict)
    limits: dict = Field(default_factory=dict)


class WorkerOverviewStatus(WorkerStatusOut):
    # Heartbeat rows are already carried by worker_rows. The legacy /status keeps its list.
    workers: list[dict] = Field(default_factory=list, exclude=True)


class WorkerOverviewOut(BaseModel):
    observed_at: datetime
    status: WorkerOverviewStatus
    process: WorkerProcessOut | None = None
    daemon: WorkerDaemonOut | None = None
    worker_rows: list[WorkerOverviewRow]
    log_included: bool = False
    errors: list[Literal["process", "daemon"]] = Field(default_factory=list)


@router.get("/worker/overview", response_model=WorkerOverviewOut)
def worker_overview(request: Request, include_log: bool = False,
                    user=Depends(require_permission("system:config"))) -> WorkerOverviewOut:
    import worker_daemon
    import worker_supervisor as sup
    from services.jobs_pkg import monitor

    log = get_logger(__name__)
    try:
        can_read_jobs = "job:read" in request.state.permissions
        status = monitor.worker_status(user, overview=True, can_read_jobs=can_read_jobs)
    except sqlite3.Error as exc:
        log.warning("worker_overview_status_failed err=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="队列或心跳暂时无法读取") from exc
    try:
        state = sup.current(strict=True)
    except (OSError, RuntimeError) as exc:
        log.warning("worker_overview_process_failed err=%s", type(exc).__name__)
        return WorkerOverviewOut(observed_at=datetime.now(timezone.utc), status=WorkerOverviewStatus(**status),
                                 worker_rows=[WorkerOverviewRow(**row) for row in
                                              monitor.overview_rows(status["workers"], None, socket.gethostname())],
                                 errors=["process", "daemon"])
    process = _process_out(state, nodes=status["workers"], include_log=include_log)
    daemon = None
    errors: list[Literal["process", "daemon"]] = []
    try:
        daemon = WorkerDaemonOut(**worker_daemon.check(process_state=state))
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        log.warning("worker_overview_daemon_failed err=%s", type(exc).__name__)
        errors.append("daemon")
    return WorkerOverviewOut(observed_at=datetime.now(timezone.utc), status=WorkerOverviewStatus(**status),
                             process=process, daemon=daemon, log_included=include_log,
                             worker_rows=[WorkerOverviewRow(**row) for row in
                                          monitor.overview_rows(status["workers"], state, socket.gethostname())],
                             errors=errors)


@router.get("/worker/process", response_model=WorkerProcessOut)
def get_worker_process(user=Depends(require_permission("system:config"))
                       ) -> WorkerProcessOut:
    """worker 进程现在在不在。以 PID 文件 + 信号探测为准，不靠内存状态。

    要 system:config 而不是"登录即可"：它与 `/worker/status` 不同——
    后者是队列的客观状态（谁都能看），这个是**进程控制面**，
    和并发设置同一个人群。
    """
    import worker_supervisor as sup
    state = sup.current()
    return _process_out(state)


@router.post("/worker/process/start", response_model=WorkerProcessOut)
def start_worker_process(payload: WorkerStartIn | None = None,
                         user=Depends(require_permission("system:config"))
                         ) -> WorkerProcessOut:
    """起一个 worker。已在跑就 409，起不来就 400 并说明原因。

    200 只代表"进程活着且写了心跳"——API 的 `ok` 与 HTTP 状态码在这里
    必须同义，否则界面会显示"成功"而队列其实不动。
    """
    import worker_supervisor as sup
    payload = payload or WorkerStartIn()
    result = sup.start(max_global=payload.max_global, per=payload.per)
    state = sup.current()
    out = _process_out(state, last_action=sup.public_message(result["message"]))
    if result["ok"]:
        return out
    # 400 而不是 409：0049 起"已经有一个在跑"不再是错误——多开是正常需求，
    # 所以真正的失败只剩"起不来"（环境问题）。原来那条 409 分支随
    # "已在跑就拒绝"的规矩一起删掉了，留着会让界面以为还有状态冲突要处理。
    raise HTTPException(status_code=400, detail=sup.public_message(result["message"]))


def _pause_daemon_before_stop(user: dict) -> None:
    import worker_supervisor as sup
    from repositories.config_log import record
    try:
        saved = sup.pause_daemon_recovery()
    except OSError as exc:
        raise HTTPException(status_code=400, detail="暂停守护失败，未执行停止，请检查运行目录权限") from exc
    record("worker_daemon", "singleton", "update", "停止前暂停守护",
           payload=saved, created_by=user["id"])


@router.post("/worker/process/stop", response_model=WorkerProcessOut)
def stop_worker_process(pause_daemon: bool = Query(False),
                        user=Depends(require_permission("system:config"))
                        ) -> WorkerProcessOut:
    """停 worker。先 SIGTERM 让它自己收尾，8 秒不退再 SIGKILL。

    停一个本来就没跑的不算错误（幂等）：界面刷新后重复点、两个人同时点，
    都不该报红。
    """
    import worker_supervisor as sup
    if pause_daemon:
        _pause_daemon_before_stop(user)
    result = sup.stop()
    state = sup.current()
    return _process_out(state, last_action=("全局守护已暂停；" if pause_daemon else "")
                        + sup.public_message("；".join(result["messages"])))


# ---------- 多开、守护与通知（0049） ----------
# worker 进程控制面在 0048 有了单实例启停；0049 把它扩成"多开 + 守护"，
# 并把状态变化通知给受影响的项目成员。

@router.post("/worker/process/start-many", response_model=WorkerProcessOut)
def start_many_workers(payload: WorkerStartIn | None = None,
                       user=Depends(require_permission("system:config"))
                       ) -> WorkerProcessOut:
    """一次起 N 个 worker。`count` 缺省 1，上限 `worker_supervisor.MAX_WORKERS`。

    与单实例的 `/start` 是同一个实现（内部按 count 循环），分成两个路由是
    为了让"起一个"这个最常见的动作不需要传参数。
    """
    import worker_supervisor as sup
    payload = payload or WorkerStartIn()
    result = sup.start(max_global=payload.max_global, per=payload.per,
                       count=int(payload.count or 1))
    state = sup.current()
    if result["ok"]:
        return _process_out(state, last_action=sup.public_message(result["message"]))
    raise HTTPException(status_code=400, detail=sup.public_message(result["message"]))


@router.post("/worker/process/stop-one", response_model=WorkerProcessOut)
def stop_one_worker(payload: WorkerStopIn,
                    pause_daemon: bool = Query(False),
                    user=Depends(require_permission("system:config"))
                    ) -> WorkerProcessOut:
    """停**指定的那一个** worker。`pid` 必填。

    `pid` 为 0 表示停全部——与 `/stop` 等价，留这条路是为了让界面只有一个
    按钮时不必判断调哪个接口。
    """
    import worker_supervisor as sup
    if pause_daemon:
        _pause_daemon_before_stop(user)
    result = sup.stop(pid=int(payload.pid) if payload.pid else None)
    state = sup.current()
    return _process_out(state, last_action=("全局守护已暂停；" if pause_daemon else "")
                        + sup.public_message("；".join(result["messages"])))


@router.post("/worker/process/clean-stale", response_model=WorkerProcessOut)
def clean_stale_worker_process(user=Depends(require_permission("system:config"))) -> WorkerProcessOut:
    import worker_supervisor as sup
    removed = sup.clean_stale()
    return _process_out(sup.current(), last_action=f"已清理 {len(removed)} 条残留 PID 登记")


@router.get("/worker/daemon", response_model=WorkerDaemonOut)
def get_worker_daemon(user=Depends(require_permission("system:config"))
                      ) -> WorkerDaemonOut:
    """守护状态：开没开、期望几个、在线几个、真的在守吗（`exposed`）。"""
    import worker_daemon
    return WorkerDaemonOut(**worker_daemon.check())


@router.put("/worker/daemon", response_model=WorkerDaemonOut)
def put_worker_daemon(payload: WorkerDaemonIn,
                      user=Depends(require_permission("system:config"))
                      ) -> WorkerDaemonOut:
    """打开/关闭守护，并设定"期望在线几个"。

    写配置之后**立刻起线程**（若刚打开）——不要求重启 API 才生效，
    否则界面上点了开关却没反应，人会以为坏了。
    """
    import worker_daemon
    try:
        saved = worker_daemon.save_config(enabled=payload.enabled, desired=payload.desired)
    except OSError as exc:
        raise HTTPException(status_code=400, detail="守护配置保存失败，请检查运行目录权限") from exc
    from repositories.config_log import record
    record("worker_daemon", "singleton", "update", "守护配置已更新",
           payload=saved, created_by=user["id"])
    if saved["enabled"]:
        worker_daemon.start_thread()
    return WorkerDaemonOut(**worker_daemon.check())


def _check_notification_viewer(user, viewer_id: int | None) -> None:
    # 同源标签页共享 Cookie。旧页面不能读取或标记另一个登录账号的收件箱。
    if viewer_id is not None and viewer_id != user["id"]:
        raise HTTPException(status_code=409, detail="登录账号已切换，请刷新页面。")


@router.get("/notifications", response_model=NotificationInboxOut)
def list_notifications(request: Request, unread_only: bool = False, limit: int = Query(30, ge=1, le=100),
                       include_job_summary: bool = False,
                       user=Depends(require_user), viewer_id: int | None = None) -> NotificationInboxOut:
    """我的通知。任何登录者都能看自己的收件箱——收件人由服务端按
    "点名的 + 所在项目的 + 管理员类"算，不由前端传。"""
    import notifications
    _check_notification_viewer(user, viewer_id)
    response = NotificationInboxOut(**notifications.inbox(
        user, limit=limit, unread_only=unread_only))
    if include_job_summary and not unread_only and "job:read" in request.state.permissions:
        response.job_counts = jobs.billing_counts(_visible_ids(user, None))
    return response


@router.post("/notifications/read", response_model=NotificationReadOut)
def mark_notifications_read(payload: NotificationReadIn,
                            user=Depends(require_user), viewer_id: int | None = None) -> NotificationReadOut:
    """标记已读。`ids` 为空表示全部已读。"""
    import notifications
    _check_notification_viewer(user, viewer_id)
    if payload.ids:
        count = notifications.mark_read(user, payload.ids)
    else:
        count = notifications.mark_all_read(user)
    return NotificationReadOut(marked=count,
                               unread=notifications.inbox(user)["unread"])
