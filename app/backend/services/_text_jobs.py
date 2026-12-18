"""文档 AI 与文本抽取共用的建单边界。"""
import sqlite3
from collections.abc import Callable

import adapters
from db import transaction
from repositories.jobs import jobs as job_repo


def _commit_text_job(
    project_id: int, episode_id: int | None, *, route: dict, prompt: str,
    params: dict, refs: list[dict], cost: dict, user_confirmed_cloud: bool,
    created_by: int | None, idempotency_key: str | None = None,
    find_existing: Callable[[], sqlite3.Row | None] | None = None,
    link_job: Callable[[int], sqlite3.Row] | None = None,
) -> tuple[sqlite3.Row, bool]:
    """返回（业务记录，是否复用）。默认返回 Job，抽取则返回与 Job 同事务创建的运行。

    调用方先完成权限、探活、计价和参数校验。两个回调只读写数据库，
    在 BEGIN IMMEDIATE 取得写锁后查重，防止并发提交都查空并各建一单。
    """
    data = {
        "project_id": project_id,
        "episode_id": episode_id,
        "shot_id": None,
        "capability": "text",
        "kind": "text",
        "execution_mode": route["execution_mode"],
        "provider_code": route["provider"],
        "model_code": route["model"].code,
        "adapter_version": adapters.MANIFEST_VERSION,
        "prompt_snapshot": prompt,
        "params": params,
        "input_refs": refs,
        "priority": 0,
        "user_confirmed_cloud": user_confirmed_cloud,
        "created_by": created_by,
        "idempotency_key": idempotency_key,
        **cost,
    }
    with transaction():
        if find_existing is not None:
            existing = find_existing()
            if existing is not None:
                return existing, True
        job = job_repo.create(data)
        return (link_job(job["id"]) if link_job is not None else job), False
