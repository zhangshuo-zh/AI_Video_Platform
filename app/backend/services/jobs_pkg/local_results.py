"""导入既有结果的事务边界。调用方先校验权限、格式并在作业卷上暂存原件。"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
import json
from pathlib import Path
import sqlite3
from typing import Literal

from fastapi import HTTPException

import jobfiles
from config import JOBS_DIR
from db import in_transaction, transaction
from repositories.jobs import jobs as job_repo


@contextmanager
def register_local_result(*, project_id: int, uid: int, capability: Literal["image", "video", "text"],
                          staged: Path, params: dict, key: str | None, episode_id: int | None = None,
                          shot_id: int | None = None, source_version: str = "", prompt_snapshot: str = "",
                          rework_of_job_id: int | None = None, elapsed_ms: int | None = None,
                          validate: Callable[[], None] | None = None,
                          match_content: Callable[[sqlite3.Row | None], sqlite3.Row | None] | None = None
                          ) -> Iterator[int]:
    """yield 后关联业务记录，提交失败则清理本次发布的原件。暂存区由调用方持有和清理。

    文件在此之前已按实际字节校验、计算 params.sha256。只在事务内做排他硬链接，
    与目录中已有文件冲突时拒绝覆盖。由本层持有最外层事务才能捕获提交失败。
    批量匹配在同一写事务内优先认请求键，仅以文件内容判断是否同一份原件。
    复用时调用方须在退出事务后、返回结果前校验原件字节，避免持写锁读大文件。
    """
    if in_transaction():
        raise RuntimeError("本地结果登记需要持有最外层事务")
    if (not staged.is_file() or staged.is_symlink() or not staged.resolve().is_relative_to(JOBS_DIR.resolve())
            or not params.get("sha256") or capability not in ("image", "video", "text")):
        raise ValueError("本地导入原件未就绪")
    published = None
    created_dirs = []
    committed = False
    try:
        with transaction():
            if validate:
                validate()
            existing = job_repo.by_key(key) if key else None
            if match_content:
                existing = match_content(existing)
            if existing is not None:
                scope = {"provider_code": "local-import", "project_id": project_id, "created_by": uid,
                         "episode_id": episode_id, "shot_id": shot_id, "capability": capability,
                         "source_version": source_version, "prompt_snapshot": prompt_snapshot,
                         "rework_of_job_id": rework_of_job_id}
                try:
                    saved = json.loads(existing["params_json"])
                except (ValueError, TypeError) as exc:
                    raise HTTPException(409, "上传记录已损坏，无法复用") from exc
                if match_content:
                    same = (existing["status"] == "succeeded" and isinstance(saved, dict)
                            and saved.get("sha256") == params["sha256"]
                            and saved.get("bytes") == params["bytes"])
                else:
                    same = saved == params
                if any(existing[k] != v for k, v in scope.items()) or not same:
                    raise HTTPException(409, "上传请求已用于其他版本，请重新选择文件")
                if not match_content:
                    original = jobfiles.artifact_at(existing["result_paths_json"], 0)
                    if original is None or not original.is_file() or original.stat().st_size != staged.stat().st_size:
                        raise HTTPException(409, "原件已被清理，请重新导入")
                yield int(existing["id"])
            else:
                inputs = None
                if shot_id and not rework_of_job_id:
                    from repositories.content import shots
                    from .dependencies import snapshot
                    inputs = snapshot(shots.get(shot_id), project_id, {}, imported=True)
                job_id, relative = job_repo.record_import(
                    source_inputs_json=inputs,
                    project_id=project_id, episode_id=episode_id, shot_id=shot_id, capability=capability,
                    source_version=source_version, params=params, prompt_snapshot=prompt_snapshot,
                    uid=uid, key=key, filename=staged.name,
                    rework_of_job_id=rework_of_job_id, elapsed_ms=elapsed_ms,
                )
                path = JOBS_DIR / relative
                for parent in (path.parent.parent, path.parent):
                    if parent.is_symlink():
                        raise HTTPException(409, "作业目录异常，请检查存储路径")
                    if not parent.exists():
                        parent.mkdir()
                        created_dirs.append(parent)
                path.hardlink_to(staged)
                published = path
                yield job_id
        committed = True
    finally:
        if not committed:
            if published is not None and published.exists() and published.samefile(staged):
                published.unlink(missing_ok=True)
            for directory in reversed(created_dirs):
                with suppress(OSError):
                    directory.rmdir()  # 仅回收本次创建且仍为空的目录
