"""画面问题返工按原镜头编号追踪。新版本只是复核候选，只有人工确认才解决问题。"""
from __future__ import annotations

import json

import access
import pilots
from composition.timing import layout
from models import ReviewIssueUpdate
from repositories import review_issues as issues
from repositories.compositions import compositions
from repositories.content import shots
from repositories.jobs import jobs

from .artifact_state import load_artifact_states, media_index
from .errors import JobInvalid, ReviewStale
from .media_selection import matches_output


def _is_current(job, item: dict, version: str, manifest: list[dict]) -> bool:
    return (job["status"] == "succeeded" and item["base_version"] == version
            and media_index(manifest, job["capability"], index=item["artifact_index"]) is not None)


def _timeline(comp) -> list[dict]:
    """优先冻结起点，旧版才回推。缺镜号、重复镜头或损坏区间都不能按现有镜序猜。"""
    try:
        rows = json.loads(comp["timeline_json"])["shots"]
        if not isinstance(rows, list) or any(
            not isinstance(s, dict) or not isinstance(s.get("video"), dict)
            or any(type(s.get(k)) is not int or s[k] < 1 for k in ("shot_id", "duration_ms", "seq"))
            or ("start_ms" in s and (type(s["start_ms"]) is not int or s["start_ms"] < 0))
            for s in rows
        ):
            return []
        starts, _ = layout(rows)
        if len(starts) != len(rows):
            return []
        for row in rows:
            row.setdefault("start_ms", starts[row["shot_id"]])
        return rows
    except (KeyError, ValueError, TypeError):
        return []


def _covers(item: dict, row: dict, last: bool, duration: int) -> bool:
    # 成片已经裁剪过。时间段和硬切使用左闭右开，叠化同时命中两镜，末镜容纳真实片尾。
    start = row["start_ms"]
    end = start + row["duration_ms"]
    t = item["start_ms"]
    if last:
        end = (duration or end) + 1
    return start < (item["end_ms"] or t + 1) and t < end


def _digest(job) -> str:
    if job["provider_code"] != "local-import":
        return ""
    try:
        params = json.loads(job["params_json"])
    except (ValueError, TypeError):
        return ""
    return params.get("sha256", "") if isinstance(params, dict) else ""


def _snapshot_index(video: dict, state, kind: str) -> int | None:
    """新快照核对选件与内容版本。旧快照只按原路径和长度定位，不推断现在选中了哪件。"""
    if video.get("artifact_version") is not None and video["artifact_version"] != state.version:
        return None
    index = video.get("artifact_index")
    if index is not None and type(index) is not int:
        return None
    return next((n for n, file in enumerate(state.manifest)
                 if (index is None or index == n) and file["path"] == video.get("path")
                 and file["size"] == video.get("bytes")
                 and media_index(state.manifest, kind, index=n) is not None), None)


class _Episode:
    """单次请求只批量读一次相关作业、清单、签字与时间线。写入复核时在同一事务内重算。"""

    def __init__(self, project_id: int, episode_id: int, entries: list[dict]):
        self.shots = {s["id"]: s for s in shots.list_by_episode(episode_id)}
        origins = {i["job_id"] for i in entries}
        versions = compositions.review_versions(project_id, episode_id, origins)
        self.comps = {c["job_id"]: c for c in versions}
        self.timelines = {jid: _timeline(row) for jid, row in self.comps.items()}
        self.latest_comp: dict = {}
        for comp in versions:
            if comp["status"] == "succeeded":
                self.latest_comp.setdefault(comp["mode"], comp)
        # 只载入来源镜头和实际派发范围内的候选，不遍历所有历史作业。
        wanted = {(t["shot_id"], t["capability"]) for item in entries
                  if item["dispatched"] and not item["resolved_at"]
                  for t in json.loads(item["targets_json"])}
        self.latest = {(r["shot_id"], r["capability"]): r["latest_media_id"]
                       for r in (jobs.shot_job_aggregates(episode_id, project_id) if wanted else [])
                       if r["latest_media_id"] and (r["shot_id"], r["capability"]) in wanted}
        ids = origins | set(self.comps) | set(self.latest.values())
        for origin in origins:
            for row in self.timelines.get(origin, []):
                jid = row["video"].get("job_id")
                if type(jid) is int and 0 < jid <= 2**53 - 1:
                    ids.add(jid)
        self.jobs = {jid: j for jid, j in jobs.get_many(ids, with_derived=False).items()
                     if j["project_id"] == project_id and j["episode_id"] == episode_id}
        self.states = load_artifact_states(self.jobs.values(), project_id=project_id)
        self.stale = set()
        if self.latest:
            from .jobs_pkg.source import job_source_stale, load_shot_references
            current = [s for sid, s in self.shots.items() if any(
                (sid, cap) in self.latest for cap in ("image", "video"))]
            assets, variants = load_shot_references(current, project_id)
            self.stale = {jid for (sid, _), jid in self.latest.items()
                          if sid in self.shots and jid in self.jobs and job_source_stale(
                              self.jobs[jid], self.shots[sid], assets, variants)}

    def _originals(self, item: dict, job, comp) -> list[dict]:
        if comp is None:
            shot = self.shots.get(job["shot_id"])
            if shot is None or job["capability"] not in ("video", "image"):
                return []
            return [dict(shot_id=shot["id"], seq=shot["seq"], summary=shot["summary"], job_id=job["id"],
                         capability=job["capability"], suggested=True, artifact_index=item["artifact_index"],
                         available=item["current"], candidate=None)]
        rows = self.timelines[comp["job_id"]]
        targets = []
        for row in rows:
            video = row["video"]
            sid = row["shot_id"]
            jid = video.get("job_id")
            kind = "image" if video.get("media_kind") == "image" else "video"
            source = self.jobs.get(jid) if type(jid) is int else None
            index = None
            if source is None or source["shot_id"] != sid or source["capability"] != kind:
                jid = None
            elif source["status"] == "succeeded":
                index = _snapshot_index(video, self.states[jid], kind)
            targets.append(dict(shot_id=sid, seq=row["seq"], summary=str(row.get("summary") or ""),
                                job_id=jid, capability=kind, artifact_index=index,
                                suggested=_covers(item, row, row is rows[-1], comp["duration_ms"]),
                                available=item["current"] and sid in self.shots and index is not None,
                                candidate=None))
        return targets

    def _candidate(self, target: dict) -> dict | None:
        key = (target["shot_id"], target["capability"])
        jid = self.latest.get(key)
        old = target["job_id"]
        if not target["available"] or not jid or jid <= old or jid not in self.jobs or jid in self.stale:
            return None
        state = self.states[jid]
        original = self.states[old]
        digest = _digest(self.jobs[old])
        if (not state.usable or state.media_path == original.manifest[target["artifact_index"]]["path"]
                or (digest and digest == _digest(self.jobs[jid]))):
            return None
        return dict(job_id=jid, artifact_index=state.media_index, base_version=state.version,
                    approved=state.approved, decision=state.decision)

    def _verification(self, targets: list[dict], comp) -> dict | None:
        if not targets or not all(t["candidate"] and t["candidate"]["approved"] for t in targets):
            return None
        if comp is None:
            candidate = targets[0]["candidate"]
            return dict(job_id=candidate["job_id"], base_version=candidate["base_version"],
                        artifact_index=candidate["artifact_index"], composition_id=None, composition_version=None)
        new = self.latest_comp.get(comp["mode"])
        if not new or new["version"] <= comp["version"]:
            return None
        jid = new["job_id"]
        state = self.states.get(jid)
        if (not state or not matches_output(state, new) or state.media_path != new["output_path"]
                or state.media_path == comp["output_path"]
                or any(s["decision"] != "approved" for s in state.current)):
            return None
        # 成片可能钉着早期作业，不能只凭版本递增或单镜通过就推断已换片。
        if self.unmatched_targets(targets, self.timelines[jid]):
            return None
        return dict(job_id=jid, artifact_index=state.media_index, base_version=state.version,
                    composition_id=new["id"], composition_version=new["version"])

    def unmatched_targets(self, targets: list[dict], shots_in_version: list[dict]) -> list[int]:
        """提交前和问题复核均按实际入片文件核对，不能只看镜头有无新签字。"""
        used = {s["shot_id"]: s["video"] for s in shots_in_version}
        missing = []
        for target in targets:
            candidate = target["candidate"]
            video = used.get(target["shot_id"], {})
            source = self.states.get(candidate["job_id"]) if candidate else None
            if (not target["available"] or not candidate or not candidate["approved"] or source is None
                    or video.get("job_id") != candidate["job_id"]
                    or _snapshot_index(video, source, target["capability"]) != candidate["artifact_index"]
                    or (video.get("sha256") is not None and video["sha256"] != source.media_sha256)):
                missing.append(target["seq"])
        return missing

    def describe(self, item: dict) -> dict:
        jid = item["job_id"]
        comp = self.comps.get(jid)
        job = self.jobs[jid]
        state = self.states[jid]
        item["current"] = _is_current(job, item, state.version, state.manifest)
        snapshot = item.pop("targets_json")
        item.pop("project_id")
        targets = self._originals(item, job, comp)
        verification = None
        if item["dispatched"]:
            live = {t["shot_id"]: t for t in targets}
            targets = json.loads(snapshot)
            for t in targets:
                found = live.get(t["shot_id"])
                t["available"] = bool(found and found["available"] and all(
                    t[k] == found[k] for k in ("job_id", "artifact_index", "capability")))
                # 复核完成时已冻结候选，继续出片不能改写这次复核的依据。
                if not item["resolved_at"]:
                    t["candidate"] = self._candidate(t)
            if not item["resolved_at"]:
                verification = self._verification(targets, comp)
        return dict(issue=item, composition_id=comp["id"] if comp else None,
                    composition_version=comp["version"] if comp else None, targets=targets,
                    dispatched=item["dispatched"], verification=verification, verified_job_id=item["verified_job_id"])


def validate_rework_cut(project_id: int, episode_id: int, plan: dict, timeline: dict) -> None:
    """发布事务内核对派发版本、已签候选和实际取片。既不改变采用关系，也不代为销项。"""
    rows = issues.episode_entries(project_id, episode_id, None, plan["issue_id"])
    if len(rows) != 1:
        raise ValueError("找不到本集返工问题，请刷新后重新核对")
    item = rows[0]
    scope = _Episode(project_id, episode_id, rows)
    origin = scope.comps.get(item["job_id"])
    if (not origin or origin["id"] != plan["source_id"] or origin["mode"] != timeline["mode"]
            or not item["dispatched"] or item["resolved_at"] or item["revision"] != plan["revision"]):
        raise ValueError("原版、问题或派发范围已变化，请回到问题返工重新核对")
    work = scope.describe(item)
    targets = work["targets"]
    picks = {(p["shot_id"], p["job_id"], p["artifact_index"]) for p in plan["picks"]}
    current = {(t["shot_id"], t["candidate"]["job_id"], t["candidate"]["artifact_index"])
               for t in targets if t["candidate"] and t["candidate"]["approved"]}
    if (not item["current"] or work["verification"] or len(picks) != len(plan["picks"])
            or len(current) != len(targets) or picks != current):
        raise ValueError("返工候选或复核状态已变化，请回到问题返工重新核对")
    missing = scope.unmatched_targets(targets, timeline["shots"])
    if missing:
        seqs = "、".join(str(n) for n in missing)
        raise ValueError(f"第 {seqs} 镜没有取用已签返工文件，请核对本集采用版后再合成")


def episode_issue_work(project_id: int, episode_id: int, job_id: int | None = None,
                       *, issue_id: int | None = None) -> dict:
    rows = issues.episode_entries(project_id, episode_id, job_id, issue_id)
    items = []
    if rows:
        scope = _Episode(project_id, episode_id, rows)
        items = [scope.describe(row) for row in rows if row["job_id"] in scope.jobs]
    return {"project_id": project_id, "episode_id": episode_id, "items": items}


def _record_action(job, item: dict, data: ReviewIssueUpdate, uid: int) -> None:
    """调用方已验证来源、问题版本和写权限。派发与复核只接收编号，快照由服务端产生。"""
    if data.action == "reopen" and not item["dispatched"]:
        return
    if data.action == "dispatch":
        if item["dispatched"] or item["resolved_at"]:
            raise ReviewStale("只能派发尚未处理的问题")
    elif not item["dispatched"] or (data.action != "reopen" and item["resolved_at"]):
        raise ReviewStale("返工状态已变化，请刷新")
    if data.action in ("cancel_dispatch", "reopen"):
        targets = issues.last_targets(item["id"])
    else:
        if not job["episode_id"]:
            raise ReviewStale("来源作业未关联分集")
        rows = episode_issue_work(job["project_id"], job["episode_id"], job["id"], issue_id=item["id"])["items"]
        if not rows:
            raise ReviewStale("问题来源已变化")
        work = rows[0]
        if data.action == "dispatch":
            selected = set(data.shot_ids or [])
            targets = [t for t in work["targets"] if t["shot_id"] in selected]
            if (not selected or len(selected) != len(data.shot_ids or []) or len(targets) != len(selected)
                    or not all(t["available"] for t in targets)):
                raise ValueError("请选择该版本中可用的镜头，不能重复")
        else:
            proof = work["verification"]
            if (not proof or proof["job_id"] != data.verification_job_id
                    or proof["base_version"] != data.verification_base_version):
                raise ReviewStale("复核版已变化或尚未完成替换，请刷新后核对")
            targets = work["targets"]
    issues.record_work(item["id"], item["revision"] + 1, data.action, uid, targets,
                       verification_job_id=data.verification_job_id,
                       verification_base_version=data.verification_base_version)


def validate_issue_submission(row: dict, uid: int | None) -> None:
    """只在入队写事务内调用，覆盖前端预检后到落库前的撤销或改派。"""
    if not all(row.get(k) for k in ("episode_id", "shot_id", "rework_of_job_id", "rework_issue_id",
                                    "rework_issue_revision")) or not uid:
        raise JobInvalid("问题返工需要指定来源作业、分集、镜头、问题和修订号")
    if not pilots.enabled("review_issues"):
        raise JobInvalid("画面问题试点已关闭")
    actor = access.recheck_permission(uid, "job:submit")
    access.recheck_permission(uid, "job:read")
    access.recheck_permission(uid, "review:read")
    access.ensure(actor, row["project_id"], "read")
    items = episode_issue_work(row["project_id"], row["episode_id"], issue_id=row["rework_issue_id"])["items"]
    for work in items:
        issue = work["issue"]
        if (work["dispatched"] and issue["current"] and not issue["resolved_at"]
                and issue["revision"] == row["rework_issue_revision"]
                and any(t["available"] and t["shot_id"] == row["shot_id"]
                        and t["job_id"] == row["rework_of_job_id"] and t["capability"] == row["capability"]
                        for t in work["targets"])):
            return
    raise JobInvalid("问题或派发范围已变化，请重新核对返工草稿")
