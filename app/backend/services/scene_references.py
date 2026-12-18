"""分集场景参考。只改显式选择的镜头和命名搭配，作业输入与回执只读。"""

import json
import uuid

from adapters import ADAPTERS
from asset_reference_data import image_sha256, stale_derived_paths
from db import transaction
from repositories.content import _images_of, assets, episodes, shots, variants
from schemas.content import SceneReferencesIn, ShotPatchIn

from .content_operations import ContentOperationError
from .content_units import _episode_presets, check_preset_slot, update_shot
from .frame_references import asset_frame_path, reference_uses


def _models() -> list[dict]:
    """仅描述参数表接受的首尾帧数量，不代表当前环境有可用的模型路由。"""
    result = []
    for adapter in ADAPTERS:
        if adapter.capability != "video":
            continue
        for model in adapter.models:
            inputs = model.as_dict()["image_inputs"]
            limit = (1 + int("last_frame_image" in inputs)) if "image" in inputs else 0
            result.append({"key": f"{adapter.code}/{model.code}", "label": model.label, "limit": limit})
    return sorted(result, key=lambda item: -item["limit"])


def _asset(project_id: int, asset_id: int):
    row = assets.get(asset_id)
    if row is None or row["project_id"] not in (None, project_id):
        raise ContentOperationError(404, "参考资产不存在或已不可见")
    return row


def _images(asset, variant=None, path: str | None = None) -> list[dict]:
    group = variant or asset
    paths = _images_of(group)
    if path is not None and path not in paths:
        return []
    stale = stale_derived_paths(group, paths)
    purposes = json.loads(group["image_purposes"])
    scope = "全局" if asset["project_id"] is None else "项目"
    label = f"{asset['name']} · {scope} #{asset['id']} / " + (variant["name"] if variant else "基础形态")
    result = []
    for ref in ([path] if path is not None else paths):
        if asset_frame_path(ref, asset["id"]) != ref:
            continue
        digest = None if ref in stale else image_sha256(ref)
        result.append({"asset_id": asset["id"], "variant_id": variant["id"] if variant else None,
                       "path": ref, "sha256": digest, "label": label, "purpose": purposes.get(ref, "")})
    return result


def _related_shots(rows, preset: dict) -> list[int]:
    """旧分镜可能留有 /files/ 前缀或绝对地址。仅提示命中，绝不隐式追加写入目标。"""
    fields = [("first_frame_image", preset["first"]), ("last_frame_image", preset["last"])]
    return [row["id"] for row in rows if any(
        ref and asset_frame_path(row[field], ref["asset_id"]) == ref["path"] for field, ref in fields
    )]


def scene_reference_catalog(episode_id: int, project_id: int, asset_id: int | None, show_receipts: bool) -> dict:
    # 只在选择具体资产时读它的文件。分集搭配本身是保存时的快照，不跟随用途槽的替换。
    if asset_id is None:
        presets = [{"name": name, **preset["scene_refs"]} for name, preset in _episode_presets(episode_id).items()
                   if "scene_refs" in preset]
        if presets:
            rows = shots.list_by_episode(episode_id)
            for preset in presets:
                preset["related_shot_ids"] = _related_shots(rows, preset)
        return {"models": _models(), "presets": presets}
    asset = _asset(project_id, asset_id)
    images = _images(asset)
    for variant in variants.list_by_asset(asset_id):
        images.extend(_images(asset, variant))
    receipts = None
    if show_receipts:
        receipts = [{key: row[key] for key in ("path", "seq", "field", "job_id")}
                    for row in reference_uses(project_id, asset_id) if row["episode_id"] == episode_id]
    return {"images": images, "receipts": receipts}


def apply_scene_references(episode_id: int, project_id: int, payload: SceneReferencesIn) -> dict:
    name = payload.name.strip()
    refs = [payload.first] + ([payload.last] if payload.last else [])
    limit = next((item["limit"] for item in _models() if item["key"] == payload.model_key), None)
    if limit is None or len(refs) > limit:
        raise ContentOperationError(422, "模型不可用或超过可传图张数，请改选支持相应首尾帧的模型")
    if len({target.shot_id for target in payload.targets}) != len(payload.targets):
        raise ContentOperationError(422, "请勿重复选择同一镜头")
    with transaction():
        presets = _episode_presets(episode_id)
        if payload.expected_version is None:
            check_preset_slot(presets, name)
        elif presets.get(name, {}).get("scene_refs", {}).get("version") != payload.expected_version:
            raise ContentOperationError(409, "搭配已更新或移除，请重新打开核对")
        for ref in refs:
            asset = _asset(project_id, ref.asset_id)
            variant = variants.get(ref.variant_id) if ref.variant_id else None
            if ref.variant_id and (variant is None or variant["asset_id"] != ref.asset_id):
                raise ContentOperationError(409, "形态已失效，请重新选择")
            if _images(asset, variant, ref.path) != [ref.model_dump()]:
                raise ContentOperationError(409, "参考图已失效或来源版本变化，请重新选择")
        asset_ids = list(dict.fromkeys(ref.asset_id for ref in refs))
        variant_ids = list(dict.fromkeys(ref.variant_id for ref in refs if ref.variant_id))
        for target in payload.targets:
            row = shots.get(target.shot_id)
            if row is None or row["episode_id"] != episode_id:
                raise ContentOperationError(404, "所选镜头不在本集")
            if limit < 2 and row["last_frame_image"]:
                raise ContentOperationError(422, "所选镜头已有尾帧，请改选能接收首尾帧的模型")
            patch = ShotPatchIn.model_validate({
                "expected_revision": target.expected_revision,
                "asset_ids": json.loads(row["asset_ids"]) + asset_ids,
                "variant_ids": json.loads(row["variant_ids"]) + variant_ids,
                "first_frame_image": payload.first.path,
                **({"last_frame_image": payload.last.path} if payload.last else {}),
            })
            update_shot(target.shot_id, patch, project_id)
        snapshot = payload.model_dump(include={"model_key", "first", "last"})
        snapshot["version"] = uuid.uuid4().hex
        presets[name] = {"asset_ids": asset_ids, "variant_ids": variant_ids, "scene_refs": snapshot}
        episodes.set_asset_presets(episode_id, presets)
    return {"version": snapshot["version"], "applied": len(payload.targets)}
