"""按本版镜头登记对象查当前资产图。图片只在预览与推理间按内容指纹对应。"""
from __future__ import annotations

import hashlib
from itertools import zip_longest

from asset_reference_data import stale_derived_paths
from repositories.content import _load_image_paths
from schemas.content import _image_purposes_of
from services.asset_vision_images import _encode, _read_reference, _select_images
from services.content_operations import ContentOperationError
from services.frame_references import asset_frame_path
from services.jobs_pkg.source import _scoped_references

from .encoding import snapshot_digest
from .service import CompositionConflict, CompositionInvalid

MAX_SELECTED = 2
_PREVIEW_LIMIT = 6
_CHANGED = "所选参考图已更换、移除或不可读，请重新打开本组核对"


def _sources(targets, project_id):
    owners, forms = _scoped_references(
        {a["id"] for a in targets},
        {v["id"] for a in targets for v in (a.get("variants") or [])},
        project_id, purposes=True)
    for asset in targets:
        aid = asset["id"]
        owner = owners.get(aid)
        if not owner or owner["kind"] != asset["kind"] or owner["name"] != asset["name"]:
            continue
        variants = asset.get("variants") or []
        if not variants:
            yield asset, owner, None
        for form in variants:
            variant = forms.get(form["id"])
            if variant and variant["asset_id"] == aid and variant["name"] == form["name"]:
                yield asset, variant, form


def _candidates(group, project_id):
    # 先取各对象的主图，再补次图。指定形态不回退到父资产或同名对象。
    entries = []
    for asset, row, form in _sources(group["targets"], project_id):
        try:
            paths = [s for s in _load_image_paths(row["ref_images"])
                     if isinstance(s, str) and asset_frame_path(s, asset["id"]) == s]
            stale = stale_derived_paths(row, paths)
            paths = [path for path in paths if path not in stale]
            if not paths:
                continue
            purposes = _image_purposes_of(row, paths)
            if any(not isinstance(p, str) for p in purposes.values()):
                continue
            ranked = _select_images(paths, purposes, [], asset["kind"])
        except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
            continue
        entries.append([(path, {
            "asset_id": asset["id"], "kind": asset["kind"], "name": str(asset["name"])[:48],
            "variant_id": form["id"] if form else None, "variant": str(form["name"])[:48] if form else None,
            "purpose": purposes.get(path, "")[:30] or "未标用途",
        }) for path in ranked[:2]])
    for tier in zip_longest(*entries):
        yield from (item for item in tier if item)


def _load(project_id, group, *, preview):
    choices: list[dict] = []
    unavailable = 0
    for i, (path, meta) in enumerate(_candidates(group, project_id)):
        if i >= _PREVIEW_LIMIT:
            break
        try:
            raw = _read_reference(path)
            meta["sha256"] = hashlib.sha256(raw).hexdigest()
            meta["key"] = snapshot_digest({"group": group["key"], "project": project_id, **meta})
            if any(item["key"] == meta["key"] for item in choices):
                continue
            choices.append({**meta, "image": _encode(raw, 320 if preview else 640)})
        except ContentOperationError:
            unavailable += 1
    return choices, unavailable


def preview_group(project_id, group):
    images, unavailable = _load(project_id, group, preview=True)
    return {"images": images, "unavailable": unavailable, "maximum": MAX_SELECTED}


def resolve(project_id, group, keys):
    if not keys:
        return []
    if len(keys) > MAX_SELECTED or len(set(keys)) != len(keys):
        raise CompositionInvalid("最多选两张不同的资产参考图")
    choices, _ = _load(project_id, group, preview=False)
    selected = {ref["key"]: ref for ref in choices}
    if any(key not in selected for key in keys):
        raise CompositionConflict(_CHANGED)
    if len({selected[k]["sha256"] for k in keys}) != len(keys):
        raise CompositionInvalid("请勿重复选择相同内容的参考图")
    return [selected[k] for k in keys]


def receipt(refs):
    return [{k: v for k, v in ref.items() if k != "image"} for ref in refs]
