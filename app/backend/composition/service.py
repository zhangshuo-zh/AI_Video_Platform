"""成片中心的服务层：建时间线、开合成 Job、读视图、回收最终产物（阶段 D）。

一次合成＝一条 `composition` 记录 ＋ 一条普通 `job`（provider=ffmpeg）。两步在
同一个事务里落库：只建了一半就会留下"有片子没作业"或"有作业没人认领"的中间态，
而那正是裁定 D2 统一提交协议时要消灭的形状。

状态不单独存：`view()` 从关联 Job 现算。Job 被删（外键 SET NULL）时显示
"关联作业已不在"，而不是凭空回到草稿。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid

import jobfiles
from artifact_fingerprint import original_matches
from config import (COMPOSE_FPS, COMPOSE_HEIGHT, COMPOSE_WIDTH)
from db import transaction
from job_media import is_composition
from repositories.compositions import compositions
from repositories.content import episodes, shots
from repositories.jobs import jobs as job_repo, retry_reason
from repositories.jobs_parts.common import JobStateConflict

from composition import timeline as timeline_mod
from composition import validators


class CompositionMissing(Exception):
    pass


class CompositionConflict(Exception):
    pass


class CompositionInvalid(Exception):
    def __init__(self, message: str, reasons: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.reasons = reasons or [message]


JOB_STATUS_LABELS = {
    "queued": "排队中", "starting": "启动中", "running": "合成中",
    "succeeded": "已完成", "failed": "失败", "cancelled": "已取消",
    "cancel_requested": "取消中", "needs_attention": "待人工核对",
}


def _usable_size(size: dict | None) -> dict | None:
    """素材那档尺寸能不能直接当输出用（偶数、在 320—3840 之内）。"""
    if not size:
        return None
    width, height = int(size.get("width") or 0), int(size.get("height") or 0)
    if not width or not height or width % 2 or height % 2:
        return None
    if not (320 <= width <= 3840 and 320 <= height <= 2160):
        return None
    return {"width": width, "height": height}


def _params(raw: dict | None, timeline: dict | None = None) -> dict:
    """合成分辨率：显式填的优先；没填就**与素材同尺寸**，最后才退到配置默认档。

    素材尺寸不合规矩（奇数、超出 320—3840）时不硬用——那时退回默认档并在
    `size_basis` 里说清为什么退，而不是悄悄产出一个宽高都不对的成片。
    """
    raw = raw or {}
    size = timeline.get("output_size") if timeline else None
    derived = _usable_size(size) if size else None
    width = int(raw.get("width") or (derived or {}).get("width") or COMPOSE_WIDTH)
    height = int(raw.get("height") or (derived or {}).get("height") or COMPOSE_HEIGHT)
    fps = int(raw.get("fps") or COMPOSE_FPS)
    if width % 2 or height % 2:
        raise CompositionInvalid(f"分辨率 {width}×{height} 不合法：宽高必须是偶数")
    if not (320 <= width <= 3840 and 320 <= height <= 2160):
        raise CompositionInvalid(f"分辨率 {width}×{height} 不合法：超出 320—3840 范围")
    if not (1 <= fps <= 60):
        raise CompositionInvalid(f"帧率 {fps} 不合法：只接受 1—60")
    if raw.get("width") or raw.get("height"):
        basis = "人填的"
    elif derived and size:
        basis = (f"与素材同尺寸（{size['same_as']}/{size['of']} 镜是 "
                 f"{width}×{height}）")
    else:
        basis = "配置默认档（这一集没有可量的素材，或素材尺寸不合规矩）"
    mode = str(raw.get("mode") or (timeline or {}).get("mode") or "standard")
    bgm_ducking = bool(raw.get("bgm_ducking", True))
    return {"width": width, "height": height, "fps": fps,
            "mode": mode, "bgm_ducking": bgm_ducking,
            "video_codec": "h264", "container": "mp4", "size_basis": basis}


def prepare_composition(project_id: int, episode_id: int, *, params: dict | None = None,
                        subtitle_path: str | None = None, shot_jobs: dict[int, int] | None = None):
    """在取得写锁前完成时间线构建与媒体验证。"""
    episode = episodes.get(episode_id)
    if episode is None or episode["project_id"] != project_id:
        raise CompositionInvalid("这一集不属于该项目")
    params = dict(params or {})
    cut_copy = params.get("cut_copy")
    if cut_copy:
        cut_copy = cut_copy.copy()
        expected = cut_copy.pop("expected_digest", None)
        row = compositions.get(cut_copy["base_id"])
        if not row or row["project_id"] != project_id or row["episode_id"] != episode_id:
            raise CompositionInvalid("只能复制本集成片")
        original = json.loads(row["params_json"])
        for key in ("width", "height", "fps", "audio_gains_db", "bgm_ducking"):
            if key not in params:
                params[key] = original.get(key)
        params.setdefault("source_audio", original.get("source_audio", "off"))
        if "foley_revision" not in params:
            params["foley_revision"] = (json.loads(row["timeline_json"]).get("foley") or {}).get("revision")
    mode = str(params.get("mode") or "standard")
    try:
        timeline = timeline_mod.build(
            project_id, episode_id, require_approved=True,
            subtitle_path=subtitle_path, shot_jobs=shot_jobs, mode=mode, cut_copy=cut_copy)
    except timeline_mod.CompositionInvalid as exc:
        raise CompositionInvalid(exc.message, exc.reasons) from exc
    # 参数在时间线之后定：没填分辨率时要按素材那一档出，而素材尺寸只有建好时间线才知道。
    # 原来先算参数再建时间线，默认就永远是配置里的 1280×720——把 640×352 的预览档放大一倍。
    from composition.timing import original_clips

    source_audio = params.get("source_audio", "auto")
    if source_audio not in ("off", "auto", "mix"):
        raise CompositionInvalid("无效的视频原声模式")
    timeline["source_audio"] = source_audio
    originals = original_clips(timeline)
    timeline.setdefault("audio", []).extend(originals)
    foley_revision = (params or {}).get("foley_revision")
    if foley_revision:
        from fastapi import HTTPException

        from composition.foley_store import freeze

        try:
            snapshot, tracks = freeze(project_id, foley_revision, timeline["total_duration_ms"])
        except HTTPException as exc:
            raise CompositionInvalid(str(exc.detail)) from exc
        timeline["foley"] = snapshot
        timeline["audio"] = [*timeline.get("audio", []), *tracks]
    if params.get("rework"):
        if cut_copy or shot_jobs is not None:
            raise CompositionInvalid("问题返工请按当前工作版合成")
        timeline["rework"] = params["rework"]
    if params.get("sidecar_path"):
        from composition import subtitles

        if subtitle_path or (cut_copy and cut_copy.get("reuse_subtitles", True)):
            raise CompositionInvalid("请只选一种字幕来源，随包字幕不能与烧录或沿用原版同时使用")
        try:
            timeline["draft_srt"] = subtitles.project_srt(
                project_id, params["sidecar_path"], timeline["total_duration_ms"])
        except subtitles.SubtitleInvalid as exc:
            raise CompositionInvalid(exc.message) from exc
    frozen = _params(params, timeline)
    if params.get("force_full"):
        frozen["force_full"] = True
    frozen["source_audio"] = source_audio
    if cut_copy:
        frozen["cut_copy"] = cut_copy
    audio_gains = params.get("audio_gains_db")
    adjusted = any(c.get("clip_gain_db") or c.get("offset_ms") for c in timeline["audio"])
    if audio_gains is not None or foley_revision or originals or adjusted:
        from schemas.composition import CompositionAudioGains

        gains = CompositionAudioGains.model_validate(audio_gains or {}).model_dump()
        frozen["audio_gains_db"] = gains
        for clip in timeline["audio"]:
            if clip["kind"] in gains:
                clip["gain_db"] = gains[clip["kind"]] + clip.get("clip_gain_db", 0)
    if cut_copy and expected:
        from composition.versions import draft_digest

        if expected != draft_digest(timeline, frozen):
            raise CompositionConflict("选片、剪点或混音在预览后已更改，请重新核对副本")
    if params.get("expected_timeline"):
        from composition.versions import draft_digest

        if params["expected_timeline"] != draft_digest(timeline, frozen):
            raise CompositionConflict("选片、剪辑、音轨或字幕已变化，请重新检查后再合成")
    return episode, timeline, frozen


def submission_id(project_id: int, user_id: int | None, key: str, *, digest: str | None = None) -> int | None:
    """只查本人在此项目提交的成片。读取回执不创建、重试或替换任何作业。"""
    job = job_repo.by_key(key)
    if job is None:
        return None
    if job["project_id"] == project_id and job["created_by"] == user_id:
        row = compositions.by_job(job["id"])
        if row and row["project_id"] == project_id and row["created_by"] == user_id:
            if digest is None:
                return int(row["id"])
            if json.loads(job["params_json"]).get("composition_request_sha256") == digest:
                return int(row["id"])
    if digest is not None:
        raise CompositionConflict("提交标识已使用，请核对原成片。修改设置后请另建一版")
    return None


def create(project_id: int, episode_id: int, created_by: int | None, *,
           params: dict | None = None, idempotency_key: str | None = None,
           pipeline_run_id: int | None = None,
           subtitle_path: str | None = None,
           shot_jobs: dict[int, int] | None = None) -> dict:
    """建一条成片记录并发起合成。返回成片视图（含 job_id）。

    `shot_jobs` 传了就按它钉每一镜用哪条作业（产线必须传，见 timeline.build）：
    产线签的是某一条，而成片默认取"最新成功"——不钉住就会被手抽重生成顶掉。
    """
    key = (idempotency_key or "").strip() or None
    digest = None
    if key:
        # 只绑定提交人确认过的输入。镜头后来又改过，也能找回原请求冻结的版本。
        request = [project_id, episode_id, created_by, params or {}, subtitle_path, shot_jobs, pipeline_run_id]
        digest = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        original = submission_id(project_id, created_by, key, digest=digest)
        if original:
            return view(original)
    prepared = prepare_composition(
        project_id, episode_id, params=params, subtitle_path=subtitle_path, shot_jobs=shot_jobs)

    try:
        row = publish_composition(prepared, created_by, pipeline_run_id, key, request_digest=digest)
    except CompositionConflict:
        # 两个请求可能同时通过初查，唯一索引决定哪一个先落库。
        original = submission_id(project_id, created_by, key, digest=digest) if key else None
        if not original:
            raise
        return view(original)
    return view(row["id"])


def _publication_version(episode, timeline: dict) -> tuple[int, str]:
    """首次发布和重试用同一个写事务内检查，防止用已改动的剪点或返工范围建新版本。"""
    project_id, episode_id = episode["project_id"], episode["id"]
    expected = [(s["shot_id"], s["seq"], s.get("revision")) for s in timeline["shots"]]
    current = [(s["id"], s["seq"], s["revision"]) for s in shots.workbench_index(episode_id)]
    if expected != current:
        raise CompositionConflict("预检期间镜头或剪点已修改，请刷新后重新提交")
    if timeline.get("rework"):
        from services.issue_work import validate_rework_cut

        try:
            validate_rework_cut(project_id, episode_id, timeline["rework"], timeline)
        except ValueError as exc:
            raise CompositionConflict(str(exc)) from exc
    version = compositions.next_version(episode_id)
    return version, f"第 {episode['seq']} 集成片 v{version}：{len(timeline['shots'])} 镜"


def retry_composition(original, created_by: int | None, *, run=None) -> sqlite3.Row:
    """按原时间线重试，绝不重新选片，也不让新作业覆盖原成片的输出和审核。"""
    with transaction():
        current = job_repo.get(original["id"])
        source = compositions.by_job(original["id"])
        if (current is None or not source or not is_composition(current) or current["shot_id"] is not None
                or any(source[k] != current[k] or source[k] != original[k] for k in ("project_id", "episode_id"))):
            raise JobStateConflict("原合成作业与成片记录不匹配，请回成片中心核对")
        if run is not None and (source["pipeline_run_id"] != run["id"]
                                or any(source[k] != run[k] for k in ("project_id", "episode_id"))):
            raise JobStateConflict("原成片与当前产线运行不匹配，请核对分集")
        if reason := retry_reason(current):
            raise JobStateConflict(reason)
        if current["superseded_by_job_id"] is not None:
            # 生成中心可能先完成重试。只复用它自己的版本，旧版软件遗留的孤立作业不可接管。
            existing = job_repo.retry(current, created_by)
            bound = compositions.by_job(existing["id"])
            try:
                binding = json.loads(existing["params_json"])
            except (TypeError, ValueError):
                binding = None
            if (not bound or not is_composition(existing) or existing["id"] != current["superseded_by_job_id"]
                    or existing["episode_id"] != source["episode_id"] or not isinstance(binding, dict)
                    or binding.get("composition_id") != bound["id"]
                    or any(bound[k] != source[k] for k in ("project_id", "episode_id", "pipeline_run_id",
                                                           "timeline_json", "params_json"))):
                raise JobStateConflict("重试作业没有匹配的成片版本，请回成片中心核对")
            return existing
        try:
            timeline = json.loads(source["timeline_json"])
            frozen = json.loads(source["params_json"])
            params = json.loads(current["params_json"])
            if (not isinstance(params, dict) or params.get("composition_id") != source["id"]
                    or not isinstance(frozen, dict) or not isinstance(timeline, dict) or not timeline.get("shots")
                    or {k: v for k, v in params.items() if k not in ("composition_id", "composition_request_sha256")} != frozen):
                raise ValueError
            episode = episodes.get(source["episode_id"])
            if not episode or episode["project_id"] != source["project_id"]:
                raise ValueError
            version, prompt = _publication_version(episode, timeline)
        except CompositionConflict as exc:
            raise JobStateConflict(str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise JobStateConflict("原合成快照不完整，请回成片中心核对") from exc
        job = job_repo.retry(current, created_by, composition_prompt=prompt)
        row = compositions.create(
            project_id=source["project_id"], episode_id=source["episode_id"],
            pipeline_run_id=source["pipeline_run_id"], version=version,
            timeline=timeline, params=frozen, job_id=job["id"], created_by=created_by)
        compositions.bind_job(job["id"], {**params, "composition_id": row["id"]})
        saved = job_repo.get(job["id"])
        if saved is None:
            raise CompositionMissing("重试作业未写入")
        return saved


def publish_composition(prepared, created_by: int | None, pipeline_run_id: int | None,
                        key: str | None, *, request_digest: str | None = None) -> sqlite3.Row:
    """把已验证的时间线与 Job 一起写入，供产线在同一事务内关联节点。"""
    episode, timeline, frozen = prepared
    project_id, episode_id = episode["project_id"], episode["id"]
    key = key or f"compose-{uuid.uuid4().hex}"
    try:
        with transaction():
            version, prompt = _publication_version(episode, timeline)
            job = job_repo.create({
                "project_id": project_id,
                "episode_id": episode_id,
                "shot_id": None,
                "capability": "video",
                "kind": "video_local",
                "execution_mode": "local",
                "provider_code": "ffmpeg",
                "model_code": "ffmpeg-compose-1",
                "adapter_version": "ffmpeg",
                "prompt_snapshot": prompt,
                "params": {"composition_id": 0, **frozen},
                "input_refs": [s["video"]["path"] for s in timeline["shots"]],
                "priority": 0,
                "idempotency_key": key,
                "billable_status": "not_billable",
                "created_by": created_by,
            })
            row = compositions.create(
                project_id=project_id, episode_id=episode_id,
                pipeline_run_id=pipeline_run_id, version=version,
                timeline=timeline, params=frozen, job_id=job["id"],
                created_by=created_by)
            # 参数里的 composition_id 要等行建出来才知道；回填到同一事务里
            job_params = {"composition_id": row["id"], **frozen}
            if request_digest:
                job_params["composition_request_sha256"] = request_digest
            compositions.bind_job(job["id"], job_params)
    except sqlite3.IntegrityError as exc:
        raise CompositionConflict(
            f"这一集的成片版本刚被另一次请求占用（{exc}）；刷新后再点一次") from exc
    return row


def view(composition_id: int, *, include_timeline: bool = True) -> dict:
    row = compositions.get(composition_id)
    if row is None:
        raise CompositionMissing("成片记录不存在")
    job = job_repo.get(row["job_id"]) if row["job_id"] else None
    row, job = _recover_if_needed(row, job)
    return _view(row, job, _status(job, row), include_timeline=include_timeline)


def _recover_if_needed(row, job):
    """崩在"Job 成功"与"回填成片行"之间时，读的时候补一次；补不出来就如实空着。

    这条路只在**真缺**的时候走：作业已成功、成片行却没有 output_path。
    已经回填过的（正常情况）一个字段都不动，所以列表里逐行调用也不产生写入。
    """
    if job is None or job["status"] != "succeeded" or row["output_path"]:
        return row, job
    try:
        record_success(job)
    except (sqlite3.Error, OSError, ValueError, validators.MediaInvalid):
        return row, job          # 补不上就照原样显示，不拿猜的值覆盖真相
    return compositions.get(row["id"]) or row, job


def list_for_project(project_id: int, episode_id: int | None = None) -> list[dict]:
    """项目（可再按集）的成片列表。**不按行回库**：

    原来这里逐条调 `view()`，每条两次查询（成片行 ＋ 它的 Job），列表越长越贵——
    而仓储那条列表 SQL 本来就把成片行的每一列带回来了，只缺 Job。
    现在是一趟成片列表 ＋ 一趟按 id 批量取 Job。
    """
    rows = compositions.list_for_project(project_id, episode_id)
    if not rows:
        return []
    jobs_by_id = job_repo.get_many([row["job_id"] for row in rows], with_derived=False)
    out = []
    for row in rows:
        job = jobs_by_id.get(int(row["job_id"])) if row["job_id"] else None
        row, job = _recover_if_needed(row, job)
        out.append(_view(row, job, _status(job, row), include_timeline=False))
    return out


def record_success(job) -> None:
    """Job 成功后把最终文件、sha256 与媒体信息抄回成片行。

    只抄一次：重复调用是幂等的，已经填过就不覆盖——成片版本不可变。
    """
    from services.artifact_state import load_artifact_states

    row = compositions.by_job(job["id"])
    if row is None or row["output_path"]:
        return
    # Worker 手里是领取时的行，只有终态行才带有刚登记的产物清单。
    if job["status"] != "succeeded":
        job = job_repo.get(job["id"])
    if job is None or job["status"] != "succeeded" or job["project_id"] != row["project_id"]:
        return
    state = load_artifact_states([job], project_id=row["project_id"], verify=True)[job["id"]]
    target = jobfiles.resolve_artifact(state.media_path) if state.usable else None
    if target is None or not state.media_sha256 or state.media_index is None:
        return
    if not original_matches(job, state.media_sha256, state.media_index):
        raise validators.MediaInvalid("成片内容与 Worker 记录的产物摘要不一致")
    receipt = jobfiles.job_dir(job["id"]) / "outputs" / f"{job['id']}-compose.json"
    info: dict = {}
    try:
        payload = json.loads(receipt.read_text(encoding="utf-8"))
        info = payload.get("observed") or {}
    except (OSError, ValueError):
        info = {}
    if not info:
        info = validators.inspect(target)
    compositions.record_output(
        row["id"], output_path=state.media_path, sha256=state.media_sha256,
        bytes_=target.stat().st_size, duration_ms=info.get("duration_ms"),
        width=info.get("width"), height=info.get("height"))


def _status(job, row) -> dict:
    if row["job_id"] is None:
        return {"code": "draft", "label": "未发起"}
    if job is None:
        return {"code": "job_missing", "label": "关联作业已不在"}
    code = job["status"]
    if code == "needs_attention":
        return {"code": "attention", "label": JOB_STATUS_LABELS[code]}
    return {"code": code, "label": JOB_STATUS_LABELS.get(code, code)}


def _view(row, job, status, *, include_timeline: bool) -> dict:
    try:
        timeline = json.loads(row["timeline_json"] or "{}")
    except ValueError:
        timeline = {}
    try:
        params = json.loads(row["params_json"] or "{}")
    except ValueError:
        params = {}
    if not params.get("mode"):
        params["mode"] = timeline.get("mode") or "standard"
    artifact_url = ""
    if job and row["output_path"]:
        try:
            paths = json.loads(job["result_paths_json"] or "[]")
            if isinstance(paths, list) and row["output_path"] in paths:
                artifact_url = f"/api/jobs/{job['id']}/artifacts/{paths.index(row['output_path'])}"
        except ValueError:
            pass
    out = {
        "id": row["id"], "project_id": row["project_id"],
        "episode_id": row["episode_id"], "episode_seq": row["episode_seq"],
        "episode_title": row["episode_title"], "version": row["version"],
        "job_id": row["job_id"], "status": status["code"],
        "status_label": status["label"],
        "job_status": job["status"] if job is not None else "",
        "error_code": (job["error_code"] if job is not None else "") or "",
        "error_message": (job["error_message"] if job is not None else "") or "",
        "params": params,
        "shot_count": len(timeline.get("shots") or []),
        "audio_count": len(timeline.get("audio") or []),
        "total_duration_ms": int(timeline.get("total_duration_ms") or 0),
        "output_path": row["output_path"] or "",
        "sha256": row["sha256"] or "",
        "bytes": row["bytes"] or 0,
        "duration_ms": row["duration_ms"] or 0,
        "width": row["width"] or params.get("width"),
        "height": row["height"] or params.get("height"),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "artifact_url": artifact_url,
        "quality_summary": ({"checked_at": row["quality_checked"], "confirmed_at": row["quality_confirmed"],
                             "errors": row["quality_errors"], "warnings": row["quality_warnings"]}
                            if row["quality_checked"] else None),
    }
    if include_timeline:
        if job and job["status"] == "succeeded":
            try:
                report = json.loads(job["resources_json"] or "{}").get("render")
            except (ValueError, TypeError, AttributeError):
                report = None
            if isinstance(report, dict):
                out["render"] = {key: report[key] for key in (
                    "mode", "base_id", "base_version", "encoded", "reused", "audio", "reason") if key in report}
        from composition.subtitles import cue_intervals

        draft = timeline.pop("draft_srt", None)
        if draft and not timeline.get("subtitles"):
            timeline["package_cues"] = cue_intervals(draft)[0]
        subtitle_items = [{key: value for key, value in item.items() if key != "text"}
                          for item in timeline.get("subtitles") or []]
        out["timeline"] = {**timeline, "subtitles": subtitle_items}
        out["audio"] = timeline.get("audio") or []
        out["subtitles"] = subtitle_items
    return out
