"""角色形象批量质检：顶部留白检测、表情撞脸相似度检测与关键视图缺失检查。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageFilter, UnidentifiedImageError

from config import FILES_DIR
from db import get_conn
from paths import resolve_within

TOP_CLIP_THRESHOLD = 0.04
EXPR_SIMILAR_THRESHOLD = 0.048
_WHITE_CHANNEL_MIN = 242


def _pixels(im: Image.Image) -> list[Any]:
    getter = getattr(im, "get_flattened_data", None)
    if callable(getter):
        return list(getter())
    return list(im.getdata())


def _safe_file(rel: str) -> Path | None:
    try:
        target = resolve_within(FILES_DIR, rel)
    except ValueError:
        return None
    if target is None or target != FILES_DIR.resolve() / rel or not target.is_file():
        return None
    return target


def _top_non_white_ratio(path: Path) -> float | None:
    """计算图片顶部 4/128 区域内非白像素占比，用于识别头冠/发髻贴顶裁切风险。"""
    try:
        with Image.open(path) as raw:
            top = raw.convert("RGB").resize((128, 128)).crop((0, 0, 128, 4))
            px = _pixels(top)
    except (OSError, UnidentifiedImageError, ValueError):
        return None
    if not px:
        return None
    hit = sum(1 for r, g, b in px if r < _WHITE_CHANNEL_MIN or g < _WHITE_CHANNEL_MIN or b < _WHITE_CHANNEL_MIN)
    return hit / len(px)


def _face_signature(path: Path) -> Image.Image | None:
    """提取中心五官带低频灰度签名，对发丝和 2px 对齐偏移保持稳健。"""
    try:
        with Image.open(path) as raw:
            face = raw.convert("L").resize((128, 128)).crop((36, 40, 92, 92))
            return face.filter(ImageFilter.GaussianBlur(3)).resize((24, 24))
    except (OSError, UnidentifiedImageError, ValueError):
        return None


def _face_diff(a: Image.Image, b: Image.Image) -> float:
    vals = _pixels(ImageChops.difference(a, b))
    return sum(vals) / (len(vals) * 255.0) if vals else 1.0


def inspect_project_characters(project_id: int) -> dict[str, Any]:
    """扫描项目下所有角色资产，返回待优化问题列表与汇总统计。"""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, name, ref_images, image_purposes
                 FROM asset
                WHERE project_id = ? AND kind = 'character'
                ORDER BY id DESC""",
            (int(project_id),),
        ).fetchall()

    items: list[dict[str, Any]] = []
    counts = {"expression_too_similar": 0, "top_clipped": 0, "missing_slots": 0}

    for row in rows:
        try:
            refs = json.loads(row["ref_images"] or "[]")
        except ValueError:
            refs = []
        try:
            purposes = json.loads(row["image_purposes"] or "{}")
        except ValueError:
            purposes = {}
        if not isinstance(refs, list):
            refs = []
        if not isinstance(purposes, dict):
            purposes = {}

        if not refs:
            continue

        by_purpose: dict[str, str] = {}
        for rel in refs:
            if not isinstance(rel, str):
                continue
            purpose = str(purposes.get(rel) or "").strip()
            if purpose and purpose not in by_purpose:
                by_purpose[purpose] = rel

        issues: list[dict[str, Any]] = []

        # 1. 关键视图缺失（已有定妆图但缺三视图或面部特写）
        missing = [slot for slot in ("三视图", "面部特写") if slot not in by_purpose]
        if missing:
            counts["missing_slots"] += 1
            issues.append({
                "code": "missing_slots",
                "label": "缺少关键视图",
                "purpose": "、".join(missing),
                "path": str(refs[0]),
                "detail": f"已有参考图但缺少「{'、'.join(missing)}」",
            })

        # 2. 特写与表情顶部留白不足检测
        portrait_slots = [
            (purpose, rel) for purpose, rel in by_purpose.items()
            if purpose == "面部特写" or purpose.startswith("表情·")
        ]
        sigs: dict[str, Image.Image] = {}
        for purpose, rel in portrait_slots:
            fpath = _safe_file(rel)
            if fpath is None:
                continue
            ratio = _top_non_white_ratio(fpath)
            if ratio is not None and ratio > TOP_CLIP_THRESHOLD:
                counts["top_clipped"] += 1
                issues.append({
                    "code": "top_clipped",
                    "label": "顶部留白不足",
                    "purpose": purpose,
                    "path": rel,
                    "top_fill_ratio": round(ratio, 4),
                    "detail": f"「{purpose}」顶部边缘非白像素占 {round(ratio * 100, 1)}%，发冠/发髻可能贴边",
                })
            sig = _face_signature(fpath)
            if sig is not None:
                sigs[purpose] = sig

        # 3. 表情撞脸检测：优先与「面部特写」比较，其次与「表情·平静」比较
        expr_entries = [(p, rel) for p, rel in portrait_slots if p.startswith("表情·") and p in sigs]
        base_purpose = "面部特写" if "面部特写" in sigs else ("表情·平静" if "表情·平静" in sigs else None)
        if base_purpose is not None:
            base_sig = sigs[base_purpose]
            base_rel = by_purpose[base_purpose]
            for purpose, rel in expr_entries:
                if purpose == base_purpose:
                    continue
                diff = _face_diff(base_sig, sigs[purpose])
                if diff <= EXPR_SIMILAR_THRESHOLD:
                    counts["expression_too_similar"] += 1
                    issues.append({
                        "code": "expression_too_similar",
                        "label": "表情区分度弱",
                        "purpose": purpose,
                        "compare_to": base_purpose,
                        "path": rel,
                        "compare_path": base_rel,
                        "diff_score": round(diff, 4),
                        "detail": f"「{purpose}」与「{base_purpose}」面部五官差异仅 {round(diff * 100, 1)}%，表情可能未拉开",
                    })

        if issues:
            items.append({
                "asset_id": int(row["id"]),
                "name": str(row["name"] or f"角色 #{row['id']}"),
                "issues": issues,
            })

    return {
        "project_id": int(project_id),
        "scanned_characters": len(rows),
        "issue_characters": len(items),
        "total_issues": sum(len(x["issues"]) for x in items),
        "counts": counts,
        "items": items,
    }
