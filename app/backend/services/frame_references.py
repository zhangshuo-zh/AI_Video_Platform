"""资产、形态和分镜共用的首尾帧路径与执行回执。"""

import json
from pathlib import Path

from config import FILES_DIR
from repositories.jobs import jobs as job_repo

_FRAME_KEYS = {"first_frame_image": "image", "last_frame_image": "last_frame_image"}


def asset_frame_path(value: str, asset_id: int) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    for prefix in ("/api/files/", "/files/", "files/"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    path = Path(value)
    if path.is_absolute():
        parent = next((root for root in (FILES_DIR.absolute(), FILES_DIR.resolve()) if path.is_relative_to(root)), None)
        if parent is None:
            return None
        path = path.relative_to(parent)
    if len(path.parts) != 2 or path.parts[0] != str(asset_id) or path.name == "..":
        return None
    return path.as_posix()


def reference_uses(project_id: int, asset_id: int) -> list[dict]:
    uses = []
    for row in job_repo.video_reference_receipts(project_id):
        receipt = json.loads(row["resources_json"])
        for field, key in _FRAME_KEYS.items():
            path = asset_frame_path(receipt.get(key, ""), asset_id)
            if path:
                current = row[field] or ""
                replaceable = not current or asset_frame_path(current, asset_id) == path
                uses.append({**{name: row[name] for name in ("job_id", "shot_id", "seq",
                                                            "episode_id", "episode_seq")},
                             "path": path, "field": field, "current": current if replaceable else "",
                             "replaceable": replaceable})
    return uses
