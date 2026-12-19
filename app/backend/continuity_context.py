"""只从同一项目、当前分集和实际资产形态解析镜间参照。"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from composition.encoding import snapshot_digest
from composition.visual_references import _candidates
from repositories.audio import clips as audio
from repositories.content import episodes, shots
from shot_generation import has_dialogue
from repositories.jobs import jobs
from services.artifact_state import load_artifact_states
from services.asset_vision_images import _encode, _read_reference
from services.content_operations import ContentOperationError
from services.jobs_pkg.source import continuity_assets, load_shot_references, shot_source_version, job_source_stale
from services.production_pkg.segment_source import _path

CATEGORIES = {"character": ["identity", "outfit"], "scene": ["scene"], "prop": ["prop"]}


@dataclass
class Context:
    plan: dict
    pictures: dict[str, str] = field(default_factory=dict)
    clips: dict[str, Path] = field(default_factory=dict)
    masters: list[str] = field(default_factory=list)

    @property
    def key(self):
        return snapshot_digest(self.plan)


def shared(current, adjacent):
    """同名不作命中。同一资产已有明确换装或道具变形时，不要求两镜同态。"""
    others = {a["id"]: a for a in adjacent}
    matches = []
    switches = []
    for item in current:
        a = others.get(item["id"])
        if not a or item["kind"] != a["kind"]:
            continue
        if item["variants"] != a["variants"]:
            switches.append(dict(name=item["name"], before=[v["name"] for v in a["variants"]],
                                 current=[v["name"] for v in item["variants"]]))
            continue
        matches.append(item)
    return matches, switches


def _images(ctx: Context, pid, targets, encode):
    # 一种只选一个已核对的对象。优先覆盖三个维度，允许再补一张同角色面部图。
    selected: set[str] = set()
    for kind in CATEGORIES:
        objects = [a for a in targets if a["kind"] == kind]
        if not objects:
            continue
        if len(objects) > 1 or len(objects[0]["variants"]) > 1:
            ctx.plan["limits"].append("多对象或多形态未逐一核验：" + "、".join(x["name"] for x in objects[:4]))
            continue
        for path, meta in _candidates(dict(targets=objects), pid):
            label = kind
            if kind in selected:
                if kind != "character" or meta["purpose"] not in ("面部特写", "侧面90°"):
                    continue
                label = "portrait"
            try:
                raw = _read_reference(path)
                if encode:
                    ctx.pictures[label] = _encode(raw, 384)
                    if kind == "character":
                        ctx.masters.append(_encode(raw, 800))
            except ContentOperationError:
                continue
            selected.add(label)
            ctx.plan["images"][label] = dict(meta, sha256=hashlib.sha256(raw).hexdigest())
        if kind not in selected:
            ctx.plan["limits"].append(objects[0]["name"]+" 未找到当前形态可用母版")


def build(job, *, encode=False) -> Context | None:
    sid, eid, pid = job["shot_id"], job["episode_id"], job["project_id"]
    if not sid or not eid or not pid:
        return None
    episode = episodes.get(eid)
    if not episode or episode["project_id"] != pid:
        return None
    order = [s["id"] for s in shots.workbench_index(eid)]
    if sid not in order:
        return None
    pos = order.index(sid)
    sides = {key: order[i] for key, i in (("prev", pos-1), ("next", pos+1)) if 0 <= i < len(order)}
    rows = shots.get_many([sid, *sides.values()])
    if any(i not in rows or rows[i]["episode_id"] != eid for i in [sid, *sides.values()]):
        return None
    owners, forms = load_shot_references(list(rows.values()), pid)
    shot = rows[sid]
    targets = continuity_assets(shot, owners, forms)
    plan: dict = dict(project_id=pid, shot_id=sid, episode_id=eid, revision=shot["revision"],
                      source=shot_source_version(shot, owners, forms), subjects=targets, images={},
                      neighbors={}, limits=[], trim=[shot["trim_in_ms"], shot["trim_out_ms"]])
    plan["dialogue"] = has_dialogue(
        (str(shot["summary"] or "")+" "+str(shot["prompt"] or "")).lower(),
        audio.list(pid, "dialogue", eid, shot_id=sid))
    plan["fixed"] = bool(re.search(r"固定(?:机位|镜头|摄影机)|机位固定|静止机位|locked tripod|fixed camera|static shot",
                                  " ".join(str(shot[k] or "") for k in ("summary", "camera_move", "prompt")).lower())
                         or shot["camera_move"] == "固定")
    ctx = Context(plan)
    _images(ctx, pid, targets, encode)
    working = jobs.working_videos(eid) if sides else {}
    candidates = {key: working[i] for key, i in sides.items() if i in working
                  and working[i]["project_id"] == pid and working[i]["shot_id"] == i}
    states = load_artifact_states(candidates.values(), project_id=pid)
    for key, i in sides.items():
        row = rows[i]
        common, changes = shared(targets, continuity_assets(row, owners, forms))
        eligible = [a for a in common if sum(t["kind"] == a["kind"] for t in targets) == 1
                    and len(a["variants"]) <= 1]
        side = dict(shot_id=i, seq=row["seq"], revision=row["revision"],
                    trim=[row["trim_in_ms"], row["trim_out_ms"]], switches=changes,
                    shared=[a["name"] for a in eligible],
                    checks=[c for a in eligible for c in CATEGORIES.get(a["kind"], [])])
        plan["neighbors"][key] = side
        other = candidates.get(key)
        if not side["checks"]:
            side["skip"] = "无同一形态的共同对象"
            continue
        if not other:
            side["skip"] = "尚无工作版视频"
            continue
        state = states[other["id"]]
        index = state.media_index
        if (state.block_reason or index is None or not state.media_sha256 or job_source_stale(
                other, shot=row, loaded_assets=owners, loaded_variants=forms, state=state)):
            side["skip"] = "邻镜来源变化或选件无效"
            continue
        path = _path(other["id"], state.manifest[index])
        if not path:
            side["skip"] = "邻镜文件不可用"
            continue
        side.update(job_id=other["id"], index=index, version=state.version, sha256=state.media_sha256,
                    adopted=bool(other["cut_binding"]), approved=state.approved)
        ctx.clips[key] = path
    return ctx
