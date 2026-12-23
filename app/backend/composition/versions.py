"""在原始快照上创建临时工作副本。副本不写回分镜，只在提交时生成新成片。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from composition import validators
from composition.audio_tracks import placement
from repositories.compositions import compositions
from repositories.jobs import jobs
from services.artifact_state import load_artifact_states
from services.media_selection import matches_output


def signed(row, *, verify=False) -> bool:
    job = jobs.get(row["job_id"]) if row["job_id"] else None
    if (not job or job["project_id"] != row["project_id"] or job["episode_id"] != row["episode_id"]
            or job["shot_id"] or job["status"] != "succeeded"):
        return False
    state = load_artifact_states([job], project_id=row["project_id"], verify=verify)[job["id"]]
    return state.whole_approved and matches_output(state, row)


@dataclass(frozen=True)
class CutCopy:
    timeline: dict
    kept: dict[int, dict]
    reuse_audio: bool
    reuse_subtitles: bool

    def overlay(self, shot_rows: list, by_shot: dict) -> tuple[list, dict]:
        # 用历史来源与剪点代入相同的时间线校验和布局。当前源版本照常检查。
        old_jobs = jobs.get_many([s["video"]["job_id"] for s in self.kept.values()], with_derived=False)
        selected = dict(by_shot)
        rows = []
        for shot in shot_rows:
            sid = shot["id"]
            old = self.kept.get(sid)
            if not old:
                rows.append(shot)
                continue
            media = old["video"]
            job = old_jobs.get(media["job_id"])
            if (job is None or job["episode_id"] != shot["episode_id"]
                    or job["project_id"] != self.timeline["project_id"] or job["shot_id"] != sid
                    or job["capability"] != "video" or job["status"] != "succeeded"):
                raise ValueError(f"第 {shot['seq']} 镜原作业已不可用，请改用工作版")
            saved = json.dumps(media)
            selected[sid] = {**dict(job), "cut_binding": saved}
            rows.append({**dict(shot), "adopted_video_json": saved,
                         **{k: old[k] for k in ("trim_in_ms", "trim_out_ms", "transition")}})
        return rows, selected

    def audio(self, starts: dict[int, int]) -> list[dict]:
        # 拟音使用原修订重新校验。按镜录制的对白、旁白随新切点平移，配乐从头开始。
        clips = []
        for clip in self.timeline["audio"]:
            if clip["kind"] == "original" or (clip["kind"] == "sfx" and not clip.get("clip_id")):
                continue
            target = validators.resolve_timeline_audio(self.timeline["project_id"], clip)
            if not target or validators.media_digest(target) != clip.get("sha256"):
                raise ValueError(f"原版音频 #{clip.get('clip_id')} 缺失或内容已变化，请检查或改用当前音轨")
            start = placement(clip["kind"], clip.get("shot_id"), starts, clip.get("offset_ms", 0))
            clips.append({**clip, "start_ms": start})
        return clips


def load_copy(project_id: int, episode_id: int, spec: dict, shot_rows: list) -> CutCopy:
    row = compositions.get(spec["base_id"])
    if not row or row["project_id"] != project_id or row["episode_id"] != episode_id:
        raise ValueError("只能复制本集成片")
    origin = json.loads(row["timeline_json"])
    if (origin.get("schema") != validators.TIMELINE_SCHEMA or origin.get("mode") != "standard"
            or origin.get("project_id") != project_id or origin.get("episode", {}).get("id") != episode_id
            or not signed(row, verify=True)):
        raise ValueError("仅支持复制签字仍有效、带文件凭据的正式成片")
    order = [s["id"] for s in shot_rows]
    if order != [s["shot_id"] for s in origin["shots"]]:
        raise ValueError("镜头已增删或调序，请按当前分镜新建成片")
    working = set(spec["working_shot_ids"])
    if working - set(order):
        raise ValueError("替换范围包含其他镜头")
    return CutCopy(origin,
                   {s["shot_id"]: s for s in origin["shots"] if s["shot_id"] not in working},
                   spec["reuse_audio"], spec["reuse_subtitles"])


def draft_digest(timeline: dict, params: dict) -> str:
    """将预览素材和参数一并核对，避免提交时吸收刚好插入的另一条试拍。"""
    data = json.dumps([timeline, params], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _clip_summary(shot: dict | None) -> dict | None:
    if not shot:
        return None
    video = shot["video"]
    return {"seq": shot["seq"], "job_id": video.get("job_id"), "index": video.get("artifact_index"),
            "in_ms": shot.get("trim_in_ms", 0), "out_ms": shot.get("trim_out_ms", 0),
            "duration_ms": shot["duration_ms"], "transition": shot.get("transition", "cut")}


def cut_changes(before: dict, after: dict) -> list[str]:
    """工作版没有渲染时长，两个冻结版之间才比较有效时长。"""
    keys = ["trim_in_ms", "trim_out_ms"]
    if "duration_ms" in before and "duration_ms" in after:
        keys.append("duration_ms")
    changes = []
    if any(before.get(k, 0) != after.get(k, 0) for k in keys):
        changes.append("剪点")
    if before.get("transition", "cut") != after.get("transition", "cut"):
        changes.append("转场")
    if before["seq"] != after["seq"]:
        changes.append("顺序")
    return changes


def difference(before: dict, after: dict, params: dict, new_params: dict) -> dict:
    old = {s["shot_id"]: s for s in before["shots"]}
    new = {s["shot_id"]: s for s in after["shots"]}
    changed, cuts = [], set()
    for sid in dict.fromkeys([*new, *old]):
        a, b = old.get(sid), new.get(sid)
        reasons = []
        if not a or not b:
            reasons.append("新增" if b else "移除")
        else:
            if any(a["video"].get(k) != b["video"].get(k)
                   for k in ("job_id", "artifact_index", "sha256", "media_kind")):
                reasons.append("换片")
            reasons.extend(cut_changes(a, b))
        if reasons:
            changed.append({"shot_id": sid, "before": _clip_summary(a), "after": _clip_summary(b),
                            "reasons": reasons})
    ids = {c["shot_id"] for c in changed}
    for left, right in zip(after["shots"], after["shots"][1:]):
        if ids.intersection({left["shot_id"], right["shot_id"]}):
            cuts.add((left["seq"], right["seq"]))

    def sounds(t):
        return [[clip.get(k) for k in ("clip_id", "kind", "sha256", "start_ms", "duration_ms",
                                      "trim_in_ms", "fade_in_ms", "fade_out_ms", "gain_db")]
                for clip in t.get("audio", [])]

    def titles(t):
        return [s.get("text", s.get("path")) for s in t.get("subtitles", [])], t.get("draft_srt", "")

    def mix(t, p):
        return ((t.get("foley") or {}).get("revision"), p.get("audio_gains_db"),
                p.get("bgm_ducking", True), p.get("source_audio", "off"))

    return {"shots": changed, "cuts": sorted(cuts),
            "duration_delta_ms": after["total_duration_ms"] - before["total_duration_ms"],
            "audio_changed": sounds(before) != sounds(after),
            "subtitles_changed": titles(before) != titles(after),
            "mix_changed": mix(before, params) != mix(after, new_params),
            "output_changed": any(params.get(k) != new_params.get(k) for k in ("width", "height", "fps", "mode"))}
