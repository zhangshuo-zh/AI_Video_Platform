"""产物清单、可用媒体与签字的统一读法。仅缓存文件摘要，审核结论总是取本次查询。"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import jobfiles
from artifact_fingerprint import Fingerprint, fingerprint, original_matches
from models import JOB_STATUSES
from repositories.reviews import reviews

from .errors import ARTIFACT_ANCHOR


_MEDIA_SUFFIXES = {
    "video": {".mp4", ".webm", ".mov", ".m4v", ".mkv"},
    "image": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"},
    "audio": {".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".opus"},
}
_MEDIA_KINDS = {
    "compose": "video", "composition": "video", "合成": "video",
    "video_local": "video", "video_cloud": "video", "tts": "audio", "music": "audio",
}


def media_index(manifest: list[dict], capability: str, *, index: int | None = None) -> int | None:
    """只选存在、非空且类型匹配的文件。显式下标绝不回退。可解码性在实际取片时检查。"""
    suffixes = _MEDIA_SUFFIXES.get(_MEDIA_KINDS.get(capability, capability), set())
    indices = range(len(manifest)) if index is None else (index,)
    return next((i for i in indices
                 if 0 <= i < len(manifest) and manifest[i]["exists"] and manifest[i]["size"] > 0
                 and Path(manifest[i]["path"]).suffix.lower() in suffixes), None)


def artifact_version_of_manifest(manifest: list[dict], *, verify: bool = False) -> str:
    return fingerprint(manifest, verify=verify).version


def artifact_version(job, *, verify: bool = False) -> str:
    return artifact_version_of_manifest(jobfiles.artifacts(job["result_paths_json"]), verify=verify)


def _artifact_anchors(manifest: list[dict]) -> list[str]:
    return [ARTIFACT_ANCHOR] + [f"{ARTIFACT_ANCHOR}:{i}" for i in range(len(manifest))]


def _job_id_of(job) -> int:
    return int(job["id"] if "id" in job.keys() else job["job_id"])


def _job_reviewable(job, manifest: list[dict]) -> tuple[bool, str]:
    """缺件仍可驳回、退回。未成功或无登记产物的作业不可审。"""
    if job["status"] != "succeeded":
        return False, (f"这条作业的状态是「{JOB_STATUSES.get(job['status'], job['status'])}」；"
                       f"只有已成功的作业才有产物可审")
    if not manifest:
        return False, "这条作业没有登记任何产物，没有可审的对象"
    return True, ""


def load_manifests(paths: dict[int, str], cache: dict[int, list[dict]] | None = None) -> dict[int, list[dict]]:
    """按作业去重。首页的待审和待合成共用同一份清单，避免重复查盘。"""
    result = cache if cache is not None else {}
    missing = [key for key in paths if key not in result]
    if missing:
        manifests = jobfiles.artifacts_many([paths[key] for key in missing])
        result.update(zip(missing, manifests, strict=True))
    return result


def current_signatures(manifest: list[dict], version: str, history: list[sqlite3.Row], *,
                       proof: Fingerprint | None = None) -> list[sqlite3.Row]:
    """旧版仅有路径、存在性和大小，不能推断签字时的内容。"""
    if not history:
        return []
    proof = proof or fingerprint(manifest)
    if proof.version != version:
        return []
    anchors = set(_artifact_anchors(manifest))
    encoded = proof.encoded
    return [s for s in history if s["base_version"] == version and s["anchor"] in anchors
            and s["artifact_sha256_json"] == encoded]


@dataclass(frozen=True)
class ArtifactState:
    manifest: list[dict]
    version: str
    media_index: int | None
    history: list[sqlite3.Row]
    current: list[sqlite3.Row]
    sign: sqlite3.Row | None
    media_sha256: str | None
    block_reason: str

    @property
    def decision(self) -> str | None:
        return self.sign["decision"] if self.sign is not None else None

    @property
    def approved(self) -> bool:
        return self.decision == "approved" and not self.block_reason and self.usable

    @property
    def whole_sign(self) -> sqlite3.Row | None:
        """成片交付只认当版整条结论。单件签字仍用于镜头、图片和明细展示。"""
        return next((row for row in self.current if row["anchor"] == ARTIFACT_ANCHOR), None)

    @property
    def whole_approved(self) -> bool:
        sign = self.whole_sign
        return self.approved and sign is not None and sign["decision"] == "approved"

    @property
    def usable(self) -> bool:
        return self.media_index is not None

    @property
    def media_path(self) -> str:
        return self.manifest[self.media_index]["path"] if self.media_index is not None else ""

    @property
    def binding(self) -> dict:
        """产线接力与合成冻结同一组选件信息，未审预演不附签字。"""
        sign = self.sign if self.approved else None
        return {"sha256": self.media_sha256, "artifact_index": self.media_index,
                "artifact_version": self.version, "review_anchor": sign["anchor"] if sign else None,
                "review_id": sign["id"] if sign else None}


def _selection(manifest: list[dict], capability: str, signs: list[sqlite3.Row],
               ) -> tuple[int | None, sqlite3.Row | None, str]:
    """允许审阅单件未签媒体。多个候选必须由唯一通过的单件签字指定。"""
    indices = [i for i in range(len(manifest))
               if media_index(manifest, capability, index=i) is not None]
    by_anchor = {s["anchor"]: s for s in signs}
    whole = by_anchor.get(ARTIFACT_ANCHOR)
    selected = [(i, by_anchor[f"artifact:{i}"]) for i in indices if f"artifact:{i}" in by_anchor]
    approved = [(i, s) for i, s in selected if s["decision"] == "approved"]
    only = indices[0] if len(indices) == 1 else None
    if whole and whole["decision"] != "approved":
        if approved:
            return None, whole, "整条与单件签字冲突，请先复核整条结论"
        return only, whole, _negative_reason(whole)
    if not indices:
        return None, whole, "缺少可用媒体，请检查文件类型和大小"
    if len(approved) > 1:
        return None, None, "多件媒体通过签字，请退回其他件，仅保留一件通过"
    if approved:
        index, sign = approved[0]
        return index, sign, ""
    if only is None:
        return None, None, "包含多件媒体，请单独选一件签字通过"
    if selected:
        sign = selected[0][1]
        if whole:
            return None, sign, "整条通过但该媒体已退回或驳回，请复核单件签字"
        return only, sign, _negative_reason(sign)
    if signs and not whole:
        return only, None, "已有签字未覆盖该媒体，请对媒体单独签字"
    return only, whole, ""


def _negative_reason(sign: sqlite3.Row) -> str:
    return "产物已被驳回" if sign["decision"] == "rejected" else "产物已被退回，请复核后重新签字"


def resolve_artifact_state(job, manifest: list[dict], history: list[sqlite3.Row], *,
                           verify: bool = False) -> ArtifactState:
    proof = fingerprint(manifest, verify=verify)
    reviewable, reason = _job_reviewable(job, manifest)
    current = current_signatures(manifest, proof.version, history, proof=proof) if reviewable else []
    index: int | None = None
    sign: sqlite3.Row | None = None
    if reviewable:
        capability = job["capability"] if "capability" in job.keys() else job["kind"]
        index, sign, reason = _selection(manifest, capability, current)
        if ((index is not None and not proof.digests[index])
                or (None in proof.digests and sign is not None and sign["anchor"] == ARTIFACT_ANCHOR)):
            reason = "产物缺失或无法校验，请检查文件并重新签字"
            index = None
        elif history and not current:
            reason = "产物已变化或历史签字缺少内容凭据，请重新核验并签字"
    digest = proof.digests[index] if index is not None else None
    if (index is not None and digest and "provider_code" in job.keys()
            and ("params_json" if job["provider_code"] == "local-import" else "resources_json") in job.keys()
            and not original_matches(job, digest, index)):
        reason = "文件与导入或生成时的内容不符，签字不可用，请恢复原件或作为新版本导入"
    state = ArtifactState(manifest, proof.version, index, history, current, sign, digest, reason)
    if "cut_binding" in job.keys() and job["cut_binding"] is not None:
        saved = json.loads(job["cut_binding"])
        if not matches_selection(state, saved, _job_id_of(job)):
            return ArtifactState(manifest, proof.version, None, history, current, sign, None,
                                 "本集采用版失效，请重新采用或撤回。" + (reason or "文件或签字与选择时不符"))
    return state


def matches_selection(state: ArtifactState, saved: dict, job_id: int) -> bool:
    """采用凭据和历史快照按同一组字段比对，不能只认作业号。"""
    return (state.approved and saved.get("job_id") == job_id
            and all(saved.get(k) == v for k, v in state.binding.items()))


def load_artifact_states(rows: Iterable, *, project_id: int | None = None,
                         verify: bool = False) -> dict[int, ArtifactState]:
    """一次批量读取作业清单与签字。跨项目时调用方先过滤作业可见性。"""
    jobs = {_job_id_of(row): row for row in rows}
    if not jobs:
        return {}
    manifests = load_manifests({key: row["result_paths_json"] for key, row in jobs.items()})
    if project_id is None:
        grouped = reviews.signs_by_targets(reviews.JOB, list(jobs))
    else:
        grouped = {}
        for sign in reviews.signs_for_jobs(project_id, list(jobs)):
            grouped.setdefault(int(sign["target_id"]), []).append(sign)
    return {key: resolve_artifact_state(job, manifests[key], grouped.get(key, []), verify=verify)
            for key, job in jobs.items()}
