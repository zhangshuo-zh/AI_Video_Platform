"""命名形态的实时影响和引用迁移。"""

import hashlib
import json
from typing import Any

from fastapi import HTTPException

import asset_studio
from access import ensure
from db import read_snapshot, transaction
from repositories.content import _images_of, variants
from repositories import variant_references as refs
from repositories.users import users

from .frame_references import asset_frame_path
from .content_operations import ContentOperationError
from .content_units import _purpose_key


def _impact(variant, shot_rows, presets, user, conn) -> dict:
    permissions = users.permissions_for(user)
    paths = set(_images_of(variant))
    frames = refs.frame_rows(conn, paths)
    rights = {}
    for row in [*shot_rows, *presets, *frames]:
        project_id = row["project_id"]
        if project_id in rights:
            continue
        try:
            ensure(user, project_id, "read")
            rights[project_id] = "read"
            if "doc:write" in permissions:
                ensure(user, project_id, "write")
                rights[project_id] = "write"
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
    by_field = ("first_frame_image", "last_frame_image")
    def shot_view(row) -> dict:
        return {**{key: row[key] for key in ("id", "project_name", "episode_seq", "seq")},
                "frames": [field for field in by_field
                           if asset_frame_path(row[field], variant["asset_id"]) in paths]}

    visible_shots = [shot_view(row) for row in shot_rows if row["project_id"] in rights]
    selected = {row["id"] for row in shot_rows}
    frame_only = [shot_view(row) for row in frames if row["id"] not in selected and row["project_id"] in rights]
    visible_presets = [{key: row[key] for key in ("id", "project_name", "episode_seq", "name")}
                       for row in presets if row["project_id"] in rights]
    signature = json.dumps([[(row["id"], row["revision"]) for row in shot_rows],
                            [(row["id"], row["name"], row["asset_presets"]) for row in presets],
                            sorted(paths)], ensure_ascii=False)
    return {"shots": visible_shots, "presets": visible_presets, "frame_only": frame_only,
            "hidden_count": len(shot_rows) + len(presets) - len(visible_shots) - len(visible_presets),
            "can_replace": all(rights.get(row["project_id"]) == "write" for row in [*shot_rows, *presets]),
            "version": hashlib.sha256(signature.encode()).hexdigest()}


def variant_deletion_impact(variant_id: int, user) -> dict:
    with read_snapshot() as conn:
        variant = refs.variant(conn, variant_id)
        if variant is None:
            raise asset_studio.VariantMissing("形态不存在")
        shot_rows, presets = refs.references(variant_id, conn)
        return _impact(variant, shot_rows, presets, user, conn)


def _replaced_ids(raw: list[int], source: int, target: int) -> list[int]:
    return list(dict.fromkeys(target if value == source else value for value in raw))


def _update_references(conn, variant_id, replacement_id, shot_rows, presets):
    for row in shot_rows:
        requirements: dict[tuple[int, int | None, str], dict[str, Any]] = {}
        for item in json.loads(row["reference_requirements"]):
            if item.get("variant_id") == variant_id:
                item["variant_id"] = replacement_id
            key = (item["asset_id"], item.get("variant_id"), _purpose_key(item["purpose"]))
            requirements.setdefault(key, item)
        ids = _replaced_ids(json.loads(row["variant_ids"]), variant_id, replacement_id)
        refs.update_shot(conn, row["id"], ids, list(requirements.values()))
    by_episode: dict[int, dict] = {}
    for row in presets:
        data = by_episode.setdefault(row["id"], json.loads(row["asset_presets"]))
        preset = data[row["name"]]
        preset["variant_ids"] = _replaced_ids(preset["variant_ids"], variant_id, replacement_id)
    for episode_id, data in by_episode.items():
        refs.update_presets(conn, episode_id, data)


def delete_variant(variant_id: int, user=None, replacement_id: int | None = None, seen_impact: str = "") -> None:
    with transaction() as conn:
        variant = variants.get(variant_id)
        if variant is None:
            raise asset_studio.VariantMissing("形态不存在")
        shot_rows, presets = refs.references(variant_id, conn)
        if shot_rows or presets:
            if replacement_id is None:
                raise ContentOperationError(409, "形态仍被分镜或搭配引用，请先选择替代形态")
            if user is None:
                raise ContentOperationError(403, "替换形态引用需要分镜编辑权限")
            current = _impact(variant, shot_rows, presets, user, conn)
            if not current["can_replace"]:
                raise ContentOperationError(403, "需要所有受影响项目的分镜编辑权限")
            if current["version"] != seen_impact:
                raise ContentOperationError(409, "影响范围已变化，请重新查看后再删除")
            target = variants.get(replacement_id)
            if target is None or replacement_id == variant_id or target["asset_id"] != variant["asset_id"]:
                raise ContentOperationError(422, "请选择同一资产的另一个形态")
            _update_references(conn, variant_id, replacement_id, shot_rows, presets)
        images = asset_studio.delete_variant(variant_id)
    for path in images:
        asset_studio.remove_imported_file(path)
