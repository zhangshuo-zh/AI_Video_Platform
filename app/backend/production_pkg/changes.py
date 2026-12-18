"""本集工作版与实际生成输入、上次有效交付的差异。只读列表不发起生成。"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import access
import pilots
from composition.versions import cut_changes
from db import transaction
from repositories import review_issues
from repositories.content import shots
from repositories.jobs import jobs
from services.artifact_state import load_artifact_states
from services.errors import ReviewMissing, ReviewStale
from services.jobs_pkg.dependencies import digest, inspect_source, source_action
from services.jobs_pkg.source import load_shot_references
from services.review_issues import dispatch_source_issue, prepare_source_issue

from .delivery import last_signed_cut


class ChangeAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    shot_id: int = Field(gt=0, le=2**53-1)
    token: str = Field(pattern="^[a-f0-9]{64}$")
    action: Literal["reuse", "rework"]
    reason: str = Field(min_length=1, max_length=450)


def _review(shot, job, state, assets, variants, issues):
    report = inspect_source(job, shot, assets, variants)
    selection = {"job_id": job["id"], **state.binding}
    decision = source_action(job, report, state)
    issue = issues.get(decision.get("issue_id")) if decision else None
    if decision and decision["action"] == "rework" and (not issue or not issue["dispatched"]):
        decision = None
    needs = bool(report["changes"] or report["unknown"]) and not decision
    return {
        **report, "selection": selection, "approved": state.approved,
        "token": digest([shot["revision"], report["fingerprint"], selection, job["source_action_json"]]),
        "block_reason": state.block_reason, "capability": job["capability"],
        "can_reuse": needs and state.approved,
        "can_rework": needs and state.usable and pilots.enabled("review_issues"),
        "decision": decision, "issue_resolved": bool(issue and issue["resolved_at"]),
    }


def _working(project_id, episode_id, rows):
    return {sid: job for sid, job in jobs.working_visuals(episode_id, rows).items()
            if job["project_id"] == project_id and job["episode_id"] == episode_id}


def _edits(shot, old, review):
    if not old:
        return ["新增镜头"]
    changes = []
    video = old["video"]
    selected = review.get("selection", {})
    if video.get("job_id") and any(video.get(k) != selected.get(k)
                                   for k in ("job_id", "artifact_index", "sha256") if k in video):
        changes.append("换片")
    return changes + cut_changes(old, dict(shot))


def episode_changes(project_id, episode_id):
    rows = shots.list_by_episode(episode_id)
    working = _working(project_id, episode_id, rows)
    states = load_artifact_states(working.values(), project_id=project_id)
    assets, variants = load_shot_references(rows, project_id)
    baseline = last_signed_cut(project_id, episode_id)
    old = {s["shot_id"]: s for s in json.loads(baseline["timeline_json"]).get("shots", [])} if baseline else {}
    issues = {r["id"]: r for r in review_issues.episode_entries(project_id, episode_id, None, None)}
    items = []
    for i, shot in enumerate(rows):
        sid = shot["id"]
        job = working.get(sid)
        review = _review(shot, job, states[job["id"]], assets, variants, issues) if job else {}
        before = old.pop(sid, None)
        edits = _edits(shot, before, review) if baseline else []
        if not job and shot["adopted_video_json"]:
            edits.append("采用文件缺失")
        if not (edits or review.get("changes") or review.get("unknown") or review.get("block_reason")):
            continue
        cuts = [[rows[k]["seq"], rows[k+1]["seq"]] for k in (i-1, i) if 0 <= k < len(rows)-1]
        trim = {key: [before.get(key, 0), shot[key]] for key in ("trim_in_ms", "trim_out_ms")
                if before and before.get(key, 0) != shot[key]}
        items.append({"shot_id": sid, "trim": trim, "seq": shot["seq"], "summary": shot["summary"],
                      "edits": edits, "cuts": cuts if edits else [], **review})
    for removed in old.values():
        items.append({"shot_id": None, "seq": removed["seq"], "edits": ["已移除"], "cuts": [],
                      "summary": removed.get("summary", "")})
    return {"episode_id": episode_id, "items": items, "total": len(rows),
            "baseline": {"id": baseline["id"], "version": baseline["version"]} if baseline else None}


def _check(project_id, episode_id, form, *, verify):
    shot = shots.get(form.shot_id)
    if shot is None or shot["episode_id"] != episode_id:
        raise HTTPException(404, "本集没有该镜头")
    job = _working(project_id, episode_id, [shot]).get(form.shot_id)
    if job is None:
        raise HTTPException(409, "工作版已变化，请刷新")
    state = load_artifact_states([job], project_id=project_id, verify=verify)[job["id"]]
    issues = {r["id"]: r for r in review_issues.entries(job)}
    report = _review(shot, job, state, *load_shot_references([shot], project_id), issues)
    if report["token"] != form.token or not report["can_" + form.action]:
        raise HTTPException(409, "输入、选片、签字或处理状态已变化，请重新核对")
    return job, report


def act(project_id: int, episode_id: int, form: ChangeAction, uid: int):
    job, report = _check(project_id, episode_id, form, verify=True)
    try:
        issue = prepare_source_issue(job, report["selection"], form.reason) if form.action == "rework" else None
        with transaction():
            actor = access.recheck_permission(uid, "review:sign")
            access.recheck_permission(uid, "job:read")
            access.ensure(actor, project_id, "write")
            job, report = _check(project_id, episode_id, form, verify=False)
            result = {"action": form.action, "reason": form.reason, "user_id": uid,
                      "at": datetime.now(UTC).isoformat(), "selection": report["selection"],
                      "fingerprint": report["fingerprint"],
                      "issue_id": dispatch_source_issue(job, issue, uid) if issue else None}
            jobs.record_source_action(job["id"], result)
            return result
    except (ReviewMissing, ReviewStale, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
