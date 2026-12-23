"""画面问题与签字共用产物版本。来源只沿同一镜头的直接返工作业读取。"""
import access
import jobfiles
from composition import validators
from db import transaction
from models import ReviewIssueIn, ReviewIssueUpdate
from repositories import review_issues as issues
from repositories.audio import clips
from repositories.content import shots
from repositories.jobs import jobs

from .artifact_state import artifact_version_of_manifest, media_index
from .audio_desk import audio_overview
from .errors import ReviewMissing, ReviewStale
from .issue_work import _is_current, _record_action


def _source(job):
    if not job["shot_id"] or not job["rework_of_job_id"]:
        return None
    src = jobs.get(job["rework_of_job_id"])
    if src and src["id"] != job["id"] and all(
        src[k] == job[k] for k in ("project_id", "episode_id", "shot_id", "capability")
    ):
        return src
    return None


def _state(job) -> tuple[str, list[dict]]:
    manifest = jobfiles.artifacts(job["result_paths_json"])
    version = artifact_version_of_manifest(manifest)
    rows = issues.entries(job)
    for item in rows:
        item["current"] = _is_current(job, item, version, manifest)
    return version, rows


def review_issues(job) -> dict:
    version, rows = _state(job)
    src = _source(job)
    return {"base_version": version, "items": rows, "source": _state(src)[1] if src else [],
            "assignees": issues.assignees(job["project_id"])}


def _check_media(job, data: ReviewIssueIn) -> None:
    manifest = jobfiles.artifacts(job["result_paths_json"])
    if job["status"] != "succeeded" or artifact_version_of_manifest(manifest) != data.base_version:
        raise ReviewStale("产物已变动，请重新打开画面")
    if job["capability"] not in ("image", "video") or media_index(
        manifest, job["capability"], index=data.artifact_index
    ) is None:
        raise ValueError("请选择有效的关键帧或镜头视频")


def _check_time(job, data: ReviewIssueIn) -> None:
    if job["capability"] == "image":
        if data.subject != "picture":
            raise ValueError("静帧只支持画面问题")
        if data.start_ms or data.end_ms is not None:
            raise ValueError("静帧无需填写时间")
        return
    if data.end_ms is not None and data.end_ms <= data.start_ms:
        raise ValueError("结束时间应晚于起点")
    path = jobfiles.artifact_at(job["result_paths_json"], data.artifact_index)
    if not path:
        raise ReviewStale("原视频已不可用")
    try:
        info = validators.inspect(path)
    except validators.MediaInvalid as exc:
        raise ValueError(str(exc)) from exc
    if not info["has_video"] or not info["duration_ms"] or (data.end_ms or data.start_ms) > info["duration_ms"]:
        raise ValueError("标记时间超出可播放范围")


def _fresh(job, assignee_id: int | None, uid: int, *, work: bool = False):
    # 媒体探测或等待写锁期间可能已被移出项目。在写事务内二次确认。
    actor = access.recheck_permission(uid, "review:sign")
    if work:
        access.recheck_permission(uid, "job:read")
    row = jobs.get(job["id"])
    if not row or not row["project_id"] or any(
        row[k] != job[k] for k in ("project_id", "episode_id", "shot_id", "capability")
    ):
        raise ReviewMissing("项目或作业不存在")
    access.ensure(actor, row["project_id"], "write")
    if work and (not row["episode_id"] or access.project_of("episode", row["episode_id"]) != row["project_id"]):
        raise ReviewMissing("问题所属分集不存在")
    if assignee_id is not None and assignee_id not in issues.assignees(row["project_id"]):
        raise ValueError("请选择当前项目的有效成员")
    return row


def _mix_inputs(project_id: int, episode_id: int) -> tuple:
    """试听预检与落笔之间的并发保护。写锁内只比对数据库字段，不探测媒体。"""
    timing = ("id", "seq", "duration", "trim_in_ms", "trim_out_ms", "transition", "adopted_video_json")
    levels = ("id", "shot_id", "kind", "status", "job_id", "path", "speaker", "duration_ms",
              "mix_enabled", "offset_ms", "clip_gain_db", "mix_revision")
    return (
        [tuple(s[k] for k in timing) for s in shots.list_by_episode(episode_id)],
        [tuple(c[k] for k in levels) for c in clips.list(project_id, None, episode_id)],
        {sid: (v["id"], v["result_paths_json"]) for sid, v in
         jobs.working_videos(episode_id, review_only=True).items()},
    )


def _check_mix(job, data: ReviewIssueIn, uid: int) -> tuple:
    """仅本镜实际工作版可引用混音，记录的是审阅依据，不是成片原声。"""
    for permission in ("audio:read", "job:read", "doc:read"):
        access.recheck_permission(uid, permission)
    if not job["shot_id"] or not job["episode_id"]:
        raise ValueError("只有镜头视频可参考工作混音")
    inputs = _mix_inputs(job["project_id"], job["episode_id"])
    desk = audio_overview(job["project_id"], job["episode_id"], {"job:read"})
    shot = next((s for s in desk["shots"] if s["shot_id"] == job["shot_id"]), None)
    binding = {"job_id": job["id"], "version": data.base_version, "index": data.artifact_index}
    if not shot or shot["binding"] != binding or data.mix_revision != desk["revision"]:
        raise ReviewStale("选片或工作混音已变化，请重新试听后再标注")
    start = shot["trim_in_ms"]
    end = start + shot["duration_ms"]
    if not start <= data.start_ms < end or (data.end_ms or 0) > end:
        raise ValueError("批注需要落在本镜剪辑范围内")
    if not any(t["enabled"] and not t["error"] and t["duration_ms"]
               and t["start_ms"] < shot["start_ms"] + shot["duration_ms"]
               and t["start_ms"] + t["duration_ms"] > shot["start_ms"] for t in desk["tracks"]):
        raise ValueError("本镜没有可用的工作混音")
    return inputs


def create_review_issue(job, data: ReviewIssueIn, uid: int) -> dict:
    _check_media(job, data)
    _check_time(job, data)  # ffprobe 不能占用写锁
    inputs = _check_mix(job, data, uid) if data.mix_revision else None
    with transaction():
        fresh = _fresh(job, data.assignee_id, uid)
        _check_media(fresh, data)
        if inputs is not None:
            for permission in ("audio:read", "job:read", "doc:read"):
                access.recheck_permission(uid, permission)
            if _mix_inputs(fresh["project_id"], fresh["episode_id"]) != inputs:
                raise ReviewStale("保存期间选片或工作混音已变化，请重新试听")
        if data.source_issue_id and not any(
            item["id"] == data.source_issue_id for item in review_issues(fresh)["source"]
        ):
            raise ReviewMissing("找不到原版意见")
        issues.create(fresh, data.model_dump(), uid)
        return review_issues(fresh)


def prepare_source_issue(job, selection: dict, reason: str) -> ReviewIssueIn:
    """整镜返工，沿用标注的媒体与时间检查。探测在外层写事务之前。"""
    data = ReviewIssueIn(base_version=selection["artifact_version"], artifact_index=selection["artifact_index"],
                         start_ms=0, x=0.5, y=0.5, note="整镜变更复核 · " + reason)
    _check_media(job, data)
    _check_time(job, data)
    return data


def dispatch_source_issue(job, data: ReviewIssueIn, uid: int) -> int:
    with transaction():
        fresh = _fresh(job, None, uid, work=True)
        _check_media(fresh, data)
        issue_id = issues.create(fresh, data.model_dump(), uid)
        update_review_issue(fresh, issue_id, ReviewIssueUpdate(
            revision=1, action="dispatch", shot_ids=[fresh["shot_id"]]), uid)
        return issue_id


def update_review_issue(job, issue_id: int, data: ReviewIssueUpdate, uid: int) -> dict:
    expected = {"assign": {"assignee_id"}, "dispatch": {"shot_ids"},
                "verify": {"verification_job_id", "verification_base_version"}}.get(data.action, set())
    if data.model_fields_set - {"action", "revision"} != expected or (
        data.action != "assign" and any(getattr(data, name) is None for name in expected)
    ):
        raise ValueError("请按操作填写处理人、返工镜头或复核版本，不可混用")
    with transaction():
        fresh = _fresh(job, data.assignee_id, uid, work=data.action in {"dispatch", "cancel_dispatch", "verify"})
        item = next((r for r in _state(fresh)[1] if r["id"] == issue_id), None)
        if not item:
            raise ReviewMissing("画面问题不存在")
        if not item["current"] or item["revision"] != data.revision:
            raise ReviewStale("产物或问题已更新，请重新查看")
        if (data.action == "resolve" and item["resolved_at"]) or (
            data.action == "reopen" and not item["resolved_at"]
        ):
            raise ReviewStale("状态已变更，请重新查看")
        if data.action == "resolve" and item["dispatched"]:
            raise ReviewStale("已派发的问题需要核对替换版本后解决")
        if data.action not in {"assign", "resolve"}:
            _record_action(fresh, item, data, uid)
        if not issues.update(job["id"], issue_id, revision=data.revision, uid=uid,
                             action=data.action, assignee_id=data.assignee_id):
            raise ReviewStale("问题已更新，请重新查看")
        return review_issues(fresh)
