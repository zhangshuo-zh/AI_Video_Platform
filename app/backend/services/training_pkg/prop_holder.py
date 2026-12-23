"""Pinned per-role portrait and linked arm/hand receipt checks. No client-supplied paths."""

from __future__ import annotations

import hashlib
import json
import math
import config
import managed_storage as fs
from prop_motion import joint_runtime
from repositories import training_storage
from . import training_images


def _portrait(project, asset):
    row = training_storage.character(project, asset)
    if not row:
        raise ValueError("角色已变更")
    purposes = json.loads(row["image_purposes"] or "{}")
    refs = training_storage.assets(project).get(asset, ("", []))[1]
    choices = [
        ref for ref in refs if purposes.get(ref) == "封面定妆" and ref.startswith(f"{asset}/")
    ]
    if len(choices) != 1:
        raise ValueError("请在资产中心为该角色指定一张单人的「封面定妆」图")
    ref = choices[0]
    with fs.locked(config.FILES_DIR, ref, exclusive=False) as (_, stream, verify):
        image = training_images.decode(stream, remaining=24000000)
        verify()
    digest = training_images.image_digest(image)
    stamp = hashlib.sha256(f"{project}/{asset}/{ref}/{digest}".encode()).hexdigest()
    return stamp, image


def binding(project, asset, *, expected=None, folder=None):
    try:
        stamp, portrait = _portrait(project, asset)
        if expected and expected != stamp:
            raise ValueError("角色定妆图已变化，请刷新图库后重新确认")
        if not joint_runtime.installed():
            raise ValueError("请配置持剑人姿态及手部跟踪环境")
        if folder is not None:
            portrait.thumbnail((1280, 1280))
            portrait.save(folder / "portrait.png")
        return dict(proof=stamp, note="已关联资产中心的封面定妆图")
    except (OSError, ValueError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError)
            else "无法读取封面定妆图，请检查角色参考图"
        )
        if expected:
            raise ValueError(reason) from exc
        return dict(proof=None, note=reason)


def _points(value, n, size, *, bounded=True):
    def valid(p):
        return (
            isinstance(p, list)
            and len(p) == 2
            and all(
                type(x) in (int, float)
                and math.isfinite(x)
                and (0 <= x < m if bounded else -m <= x <= 2 * m)
                for x, m in zip(p, size, strict=True)
            )
        )

    return isinstance(value, list) and len(value) == n and all(valid(p) for p in value)


def validate(report, size, enabled):
    auto = report["auto"]
    rows = auto.get("holder", [])
    count = len(report["frames"])
    if not isinstance(rows, list) or len(rows) != (count if enabled else 0):
        raise ValueError("持剑人回执与请求或帧数不符")
    if not enabled:
        return
    blocked = {
        "absent": "unresolved",
        "hand": "unresolved",
        "grip": "unresolved",
        "short": "unresolved",
        "lookalike": "ambiguous",
        "competing": "ambiguous",
        "crossing": "overlap",
    }
    cuts = set(auto["cuts"])
    for i, record in enumerate(rows):
        state = auto["ownership"][i]
        if not isinstance(record, dict):
            raise ValueError("持剑人记录格式异常")
        reason = record.get("reason")
        if state not in ("matched", "returned"):
            if not isinstance(reason, str) or blocked.get(reason) != state or len(record) != 1:
                raise ValueError("身份暂停与证据不一致")
            continue
        near = record.get("nearby")
        match = record.get("match")
        width = record.get("width")
        if (
            reason not in ("linked", "flow")
            or not _points(record.get("arm"), 3, size, bounded=False)
            or not _points([record.get("head")], 1, size, bounded=False)
            or not _points(record.get("hand"), 21, size)
            or not _points(record.get("blade"), 2, size)
            or not isinstance(near, list)
            or len(near) > 4
            or any(not _points(h, 21, size, bounded=False) for h in near)
            or not isinstance(match, list)
            or len(match) != 2
            or all(v is None for v in match)
            or any(
                v is not None and (type(v) not in (int, float) or not 0 <= v <= 1) for v in match
            )
            or not isinstance(width, (int, float))
            or isinstance(width, bool)
            or not 0 < width < max(size)
        ):
            raise ValueError("持剑人肩肘腕、手指或剑身证据不完整")
        guard = report["tracks"]["guard"]["rows"][i]
        if reason == "flow":
            prior = next(
                (j for j in (i - 1, i - 2) if j >= 0 and rows[j].get("reason") == "linked"), None
            )
            later = next(
                (
                    j
                    for j in (i + 1, i + 2)
                    if j < count and isinstance(rows[j], dict) and rows[j].get("reason") == "linked"
                ),
                None,
            )
            if (
                auto["mode"] != "swing"
                or state != "matched"
                or prior is None
                or later is None
                or later - prior > 3
                or any(j in cuts for j in range(prior + 1, later + 1))
                or guard["raw"] is not None
                or (guard["painted"] and guard["state"] != "recovered")
            ):
                raise ValueError("手部光流补偿缺少同镜头的前后直接观测")
