"""取片规则与单镜快照。固定版本不回退，只有预演允许用静帧。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import jobfiles
from composition import validators
from composition.timing import trim_window
from config import FILES_DIR
from models import JOB_STATUSES
from paths import resolve_within
from repositories.jobs import jobs as job_repo

if TYPE_CHECKING:
    from services.artifact_state import ArtifactState


def _shot_review(job, state: ArtifactState) -> tuple[str, str]:
    """保留审核依据，方便预检、合成和成片明细解释选片结果。"""
    if state.approved:
        return "approved", f"作业 #{job['id']} 的第 {(state.media_index or 0) + 1} 件产物已通过审核"
    if state.block_reason:
        return "rejected", f"作业 #{job['id']} 不可采用。{state.block_reason}"
    return "missing", f"作业 #{job['id']} 的产物还没有审核签字"


def animatic_images(project_id: int, episode_id: int, missing: dict,
                     loaded_assets: dict, loaded_variants: dict) -> dict:
    """只扫描缺少已签视频的镜头。分页后仍优先已通过的关键帧，每镜只保留最佳一件。"""
    from services import job_source_stale
    from services.artifact_state import load_artifact_states

    if not missing:
        return {}
    best: dict = {}
    before_id: int | None = None
    while True:
        page = job_repo.list([project_id], status="succeeded", capability="image",
                             episode_id=episode_id, before_id=before_id, limit=200)
        if not page:
            break
        candidates = [row for row in page if row["shot_id"] in missing]
        states = load_artifact_states(candidates, project_id=project_id, verify=True)
        for job in candidates:
            sid = job["shot_id"]
            state = states[job["id"]]
            if state.block_reason or not state.usable:
                continue
            rank = (state.approved, job["finished_at"] or "", job["id"])
            if sid in best and rank <= best[sid][0]:
                continue
            if not job_source_stale(job, missing[sid], loaded_assets, loaded_variants, state=state):
                best[sid] = (rank, job, state)
        before_id = page[-1]["id"]
    return {sid: (job, state) for sid, (_, job, state) in best.items()}


def _pick_animatic_source(shot, image, loaded_assets: dict, loaded_variants: dict,
                          ) -> tuple[str, Path, int | None, str, str] | None:
    """预演优先用通过审核的关键帧，其次是可用的未审草图、分镜首帧和参考图。"""
    from services import shot_asset_ids, shot_variant_ids

    if image:
        job, state = image
        target = jobfiles.resolve_artifact(state.media_path)
        if target is not None:
            verdict, why = _shot_review(job, state)
            return state.media_path, target, int(job["id"]), verdict, why

    # 2) 分镜首帧（FILES_DIR）
    rel = str(shot["first_frame_image"] or "").strip()
    if rel:
        target = resolve_within(FILES_DIR, rel)
        if target is not None and target.is_file():
            return rel, target, None, "animatic", "采用镜头首帧参考图预演"

    for ids, rows, label in ((shot_variant_ids(shot), loaded_variants, "形态"),
                             (shot_asset_ids(shot), loaded_assets, "资产")):
        for key in sorted(ids):
            row = rows.get(key)
            if not row:
                continue
            try:
                refs = json.loads(row["ref_images"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(refs, list):
                continue
            for ref in refs:
                if not isinstance(ref, str) or not ref:
                    continue
                target = resolve_within(FILES_DIR, ref)
                if target is not None and target.is_file():
                    return ref, target, None, "animatic", f"采用{label}「{row['name']}」参考图预演"
    return None


def _video(shot, job, *, pinned, fixed, stale, states, animatic, require_approved):
    """只有允许静帧回退时返回 None，其他问题直接定位到原镜头。"""
    label = f"第 {shot['seq']} 镜"
    fallback = animatic and not fixed and not pinned
    if not job:
        if fixed:
            raise ValueError(f"{label}本集采用版作业不在了，请重新采用或撤回")
        if fallback:
            return None
        raise ValueError(label + ("没有产线签过的视频作业" if pinned else "没有成功的视频作业"))
    jid = job["id"]
    if jid in stale:
        if fallback:
            return None
        raise ValueError(f"{label}的素材是旧版分镜／资产生成的（源内容已变），请在本集变更中核对，确认沿用或返工后重新签字")
    state = states[jid]
    verdict, why = _shot_review(job, state)
    target = jobfiles.resolve_artifact(state.media_path) if state.media_path else None
    if state.block_reason or (require_approved and not state.approved) or target is None:
        if fallback:
            return None
        if target is None and not state.block_reason:
            why = f"的视频产物不在了（作业 #{jid}）"
        raise ValueError(label + why)
    return state.media_path, target, int(jid), verdict, why


def pinned_video(project_id, episode_id, shot, job):
    if not job:
        return None
    label = f"第 {shot['seq']} 镜钉的作业 #{job['id']}"
    if int(job["shot_id"] or 0) != shot["id"] or job["episode_id"] != episode_id:
        raise ValueError(f"{label} 不属于这一镜")
    if job["capability"] != "video" or job["project_id"] != project_id:
        raise ValueError(f"{label} 不是本项目的视频作业")
    if job["status"] != "succeeded":
        raise ValueError(f"{label} 状态是「{JOB_STATUSES.get(job['status'], job['status'])}」，不是成功")
    return job


def freeze_shot(shot, job, *, selection, animatic, require_approved, stale, states,
                image, assets, variants) -> dict:
    """按同一来源生成画面、签字、剪点和实测时长，供预检和正式入队使用。"""
    from services.jobs_pkg.source import continuity_assets

    label = f"第 {shot['seq']} 镜"
    fixed = selection in ("history", "adopted")
    planned = max(0, int(round(float(shot["duration"] or 0) * 1000)))
    source = _video(shot, job, pinned=selection == "pipeline", fixed=fixed, stale=stale, states=states,
                    animatic=animatic, require_approved=require_approved)
    still = source is None
    if still:
        source = _pick_animatic_source(shot, image, assets, variants)
        if not source:
            raise ValueError(f"{label}没有已过审视频，也找不到可用的关键帧或参考图")
    rel, target, jid, verdict, why = source
    kind = "关键帧" if still else "视频"
    try:
        binding = validators.media_binding(states[jid] if jid is not None else None, target)
        info = validators.inspect_bound(target, binding["sha256"])
    except validators.MediaInvalid as exc:
        raise ValueError(f"{label}的{kind}读不出来：{exc.message}") from exc
    if not info["has_video"]:
        raise ValueError(label + ("的关键帧里没有图像流" if still else "的文件里没有视频流"))
    raw = max(500, planned or 3000) if still else int(info["duration_ms"] or 0)
    if raw < 100:
        raise ValueError(f"{label}的视频时长无效（{raw}ms）")
    try:
        start, end = trim_window(int(shot["trim_in_ms"] or 0), int(shot["trim_out_ms"] or 0), raw, strict=fixed)
    except (validators.MediaInvalid, ValueError) as exc:
        raise ValueError(f"{label}的{exc}") from exc
    return {
        "shot_id": int(shot["id"]), "revision": int(shot["revision"]), "selection": selection,
        "seq": int(shot["seq"]), "summary": shot["summary"],
        "continuity_assets": continuity_assets(shot, assets, variants),
        "duration_ms": end - start, "raw_duration_ms": raw, "planned_duration_ms": planned,
        "trim_in_ms": start, "trim_out_ms": end if shot["trim_out_ms"] else 0,
        "transition": shot["transition"] or "cut",
        "video": {"job_id": jid, **binding, "path": rel, "media_kind": "image" if still else "video",
                  "source_root": "files" if jid is None else "jobs", "bytes": info["bytes"],
                  "has_audio": bool(not still and info.get("has_audio")),
                  "width": info["width"], "height": info["height"], "review": verdict, "review_note": why},
    }
