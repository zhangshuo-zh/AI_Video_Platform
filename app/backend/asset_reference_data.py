"""资产尺寸与参考图的母图血缘。"""
import hashlib
import json
import sys

from typing_extensions import TypedDict

from config import FILES_DIR
from paths import resolve_within


class PropDimensions(TypedDict, total=False):
    length_mm: int | float
    width_mm: int | float
    thickness_mm: int | float
    is_estimated: bool


def clean_prop_dimensions(value: dict) -> dict:
    dimensions = {}
    for key in ("length_mm", "width_mm", "thickness_mm"):
        number = value.get(key)
        if isinstance(number, (int, float)) and not isinstance(number, bool) and 0 < number <= sys.float_info.max:
            dimensions[key] = number
    if isinstance(value.get("is_estimated"), bool):
        dimensions["is_estimated"] = value["is_estimated"]
    return dimensions


def primary_image(images, purposes):
    for path in images:
        if purposes.get(path) in ("封面定妆", "正面全貌", "全景定调"):
            return path
    return images[0] if images else None


def image_sha256(ref):
    path = resolve_within(FILES_DIR, ref)
    if path is None or path != FILES_DIR.resolve() / ref:
        return None
    try:
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        return None


def stale_derived_paths(row, images):
    if "image_lineage_json" not in row.keys():
        return []
    records = json.loads(row["image_lineage_json"])
    if not records:
        return []
    parent = primary_image(images, json.loads(row["image_purposes"]))
    digest = image_sha256(parent) if parent else None
    return [path for path in images if path in records and
            (records[path]["parent_path"] != parent or records[path]["parent_sha256"] != digest)]


def record_lineage(conn, asset_id, variant_id, derived, parent, digest):
    table = "asset_variant" if variant_id is not None else "asset"
    conn.execute(
        f"""UPDATE {table} SET image_lineage_json = json_patch(image_lineage_json, ?)
            WHERE id = ? AND EXISTS (SELECT 1 FROM json_each(ref_images) WHERE value = ?)""",
        (json.dumps({derived: {"parent_path": parent, "parent_sha256": digest}}),
         variant_id or asset_id, derived),
    )
