"""按镜头生成本集待办，再从同一批目标汇总阶段。"""
from __future__ import annotations

from collections import defaultdict
import sqlite3
from typing import TYPE_CHECKING
from dataclasses import dataclass, field

from repositories.jobs import batch_retry_reason, jobs
from .state import DONE, FAILED, NEEDS, PENDING, _stage


if TYPE_CHECKING:
    from services.artifact_state import ArtifactState

_UNAVAILABLE = "引用资产或形态不可用"
_FAILURES = {"failed": "最新生成失败", "cancelled": "最新生成已取消", "needs_attention": "最新作业待人工核对"}


@dataclass
class EpisodeProgress:
    total: int
    assets: set[int] = field(default_factory=set)
    incomplete_assets: set[int] = field(default_factory=set)
    asset_issues: set[str] = field(default_factory=set)
    blocked: int = 0
    no_prompt: int = 0
    no_refs: int = 0
    incomplete_shots: int = 0
    succeeded: int = 0
    running: int = 0
    retryable: int = 0
    tasks: list[dict] = field(default_factory=list)
    handoffs: list[dict] = field(default_factory=list)

    def add_shot(self, base: dict, shot: dict, assets: dict[int, dict],
                 variants: dict[int, dict], missing_purposes: set[int]) -> bool:
        self.no_prompt += int(not shot["has_prompt"])
        self.no_refs += int(not shot["asset_ids"])
        self.incomplete_shots += int(not shot["has_prompt"] or not shot["asset_ids"])
        self.assets.update(shot["asset_ids"])
        issues: set[str] = set()
        selected: dict[int, list[dict]] = defaultdict(list)
        for vid in shot["variant_ids"]:
            variant = variants.get(vid)
            if variant and variant["asset_id"] in shot["asset_ids"]:
                selected[variant["asset_id"]].append(variant)
            else:
                # 形态硬删除后未必能反查父资产。单列阻塞镜头，不臆测是哪项资产。
                issues.add(_UNAVAILABLE)
        for aid in shot["asset_ids"]:
            asset = assets.get(aid)
            missing: set[str] = set()
            if asset is None:
                missing.add(_UNAVAILABLE)
            else:
                if not asset["has_consistency"]:
                    missing.add("缺一致性提示词")
                if any(not item["image_count"] for item in selected.get(aid, [asset])):
                    missing.add("缺参考图")
                if aid in missing_purposes:
                    missing.add("缺指定用途的参考图")
            if missing:
                self.incomplete_assets.add(aid)
                issues.update(missing)
        if issues:
            self.blocked += int(_UNAVAILABLE in issues)
            self.asset_issues.update(issues)
            self.tasks.append({**base, "group": "assets", "note": "、".join(sorted(issues))})
        return bool(issues)

    def add_video(self, base: dict, job: sqlite3.Row, states: dict[int, ArtifactState]) -> None:
        from services.artifact_state import media_index

        status, jid, source = job["status"], job["id"], job["rework_of_job_id"]
        payload = {**base, "job_id": jid, "source_job_id": source}
        if status in _FAILURES:
            self.retryable += int(not batch_retry_reason(job))
            self.tasks.append({**payload, "group": "failed", "note": _FAILURES[status]})
        elif status == "succeeded":
            state = states[jid]
            if not state.usable and media_index(state.manifest, "video") is None:
                self.tasks.append({**payload, "group": "failed", "note": "最新作业产物不可读"})
                return
            self.succeeded += 1
            if state.approved:
                return
            returned = state.usable and state.decision in ("returned", "rejected")
            self.tasks.append({
                **payload, "group": "rework" if returned or source is not None else "review",
                "note": state.block_reason or ("返工新版待审" if source is not None else "最新视频待审"),
                "can_review": True, "replacement_ready": source is not None and not state.block_reason,
            })
        else:
            self.running += 1
            self.handoffs.append({**base, 'job_id': jid, 'kind': 'running', 'note': '视频排队或执行中'})
            if source is not None:
                self.tasks.append({**payload, "group": "rework", "note": "返工作业进行中"})

    def asset_stage(self) -> dict:
        pending = len(self.incomplete_assets)
        affected = sum(t["group"] == "assets" for t in self.tasks)
        issues = self.asset_issues
        return _stage(
            "assets", status=(FAILED if self.blocked else NEEDS if pending else
                              DONE if self.assets else PENDING),
            done=len(self.assets) - pending, total=len(self.assets), pending=pending, blocked=self.blocked,
            note=(f"{pending} 个待补资产，{affected} 镜受影响，{len(issues)} 类问题（{'、'.join(sorted(issues))}）"
                  if affected else "引用到的资产都齐" if self.assets else "本集尚未引用资产"))

    def storyboard_stage(self) -> dict:
        return _stage(
            "storyboard", status=PENDING if not self.total else NEEDS if self.incomplete_shots else DONE,
            done=self.total - self.incomplete_shots, total=self.total, pending=self.incomplete_shots,
            note=(f"{self.no_prompt} 镜没提示词、{self.no_refs} 镜没引用资产"
                  if self.total else "还没有镜头"))


def episode_progress(project_id: int, episode_id: int) -> EpisodeProgress:
    return episode_progresses(project_id, [episode_id])[episode_id]


def episode_progresses(project_id: int, ids: list[int]) -> dict[int, EpisodeProgress]:
    from services.artifact_state import load_artifact_states
    from services.content_units import prepare_assets_by_episode

    prepared = prepare_assets_by_episode(ids, project_id, for_progress=True)
    latest = {sid: job for sid, job in jobs.latest_jobs_by_shot(ids).items()
              if job["project_id"] == project_id}
    states = load_artifact_states((j for j in latest.values() if j["status"] == "succeeded"),
                                  project_id=project_id)
    return {eid: _progress(eid, prep, latest, states) for eid, prep in prepared.items()}


def _progress(episode_id: int, prep: dict, latest: dict[int, sqlite3.Row],
              states: dict[int, ArtifactState]) -> EpisodeProgress:
    assets = {a["id"]: a for a in prep["assets"]}
    variants = {v["id"]: v for v in prep["variants"]}
    missing_purposes: dict[int, set[int]] = defaultdict(set)
    for item in prep["missing_purposes"]:
        missing_purposes[item["seq"]].add(item["asset_id"])
    result = EpisodeProgress(len(prep["shots"]))
    for shot in prep["shots"]:
        base = {"shot_id": shot["id"], "seq": shot["seq"]}
        needs_assets = result.add_shot(base, shot, assets, variants, missing_purposes[shot["seq"]])
        if (job := latest.get(shot["id"])) is not None and job["episode_id"] == episode_id:
            # 已签视频无需等素材库补齐才能做合成预检。失效、退回时恢复普通缺口。
            if needs_assets and job["id"] in states and states[job["id"]].approved:
                result.tasks[-1]["optional"] = True
            result.add_video(base, job, states)
        elif not needs_assets:
            # 有素材缺口时先沿用原来的逐镜入口，补齐后再推进同一镜。
            missing = [label for key, label in (("has_prompt", "提示词"), ("asset_ids", "资产引用"))
                       if not shot[key]]
            result.handoffs.append({**base, "kind": "storyboard" if missing else "video",
                                    "note": "补充" + "和".join(missing) if missing else "导入视频或预检后生成"})
    return result
