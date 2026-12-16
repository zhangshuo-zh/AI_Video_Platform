"""文本任务提交与输入快照。"""
import hashlib
import json
import sqlite3
from dataclasses import dataclass

import adapters
import docai
from db import transaction
from repositories.jobs import jobs as job_repo
from ..errors import Conflict
from .routing import adapt_text_params, text_ai_route
from .pricing import resolve_text_job_cost
from .context import _ai_input, build_doc_ai_context
from .options import _project_draft_doc


@dataclass(frozen=True)
class _Submission:
    key: str
    fingerprint: str
    project_id: int
    user_id: int | None

    def existing(self) -> sqlite3.Row | None:
        row = job_repo.by_key(self.key)
        if row is None:
            return None
        try:
            refs = json.loads(row["input_refs_json"])
        except (ValueError, TypeError):
            refs = []
        if (row["project_id"] != self.project_id or row["created_by"] != self.user_id
                or not isinstance(refs, list) or not refs or not isinstance(refs[0], dict)
                or refs[0].get("submission_digest") != self.fingerprint):
            raise Conflict("该提交标识已用于另一份请求，请重新发起。")
        return row


def _identity(payload, project_id, user_id, operation, doc_id=None):
    key = payload.idempotency_key
    if not key:
        return None
    # 使用通用作业 API 不接受的前缀，避免两个接口的客户端键发生碰撞。
    scoped = hashlib.sha256(f"{user_id}:{key}".encode()).hexdigest()
    body = [operation, project_id, doc_id, payload.model_dump(mode="json", exclude={"idempotency_key"})]
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return _Submission(f"docai/{scoped}", digest, project_id, user_id)


def _create_text_job(project_id, episode_id, *, route, prompt, params, refs, cost,
                     user_confirmed_cloud, created_by, identity: _Submission | None) -> sqlite3.Row:
    """三个文本入口均在验价和权限检查后调用，保留各自的输入快照。"""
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
        **cost,
    }
    # 远程探活、计价和组装提示词均已完成，短写事务仅保护最终查重与建单。
    with transaction():
        if identity is not None:
            existing = identity.existing()
            if existing is not None:
                return existing
            refs[0]["submission_digest"] = identity.fingerprint
            data["idempotency_key"] = identity.key
        return job_repo.create(data)


def submit_project_draft_job(project_id: int, payload, created_by: int | None,
                             actor: str) -> sqlite3.Row:
    """把一次项目级起草落成 text Job；此时不创建文档，结果只进预览。"""
    identity = _identity(payload, project_id, created_by, "draft")
    if identity and (previous := identity.existing()) is not None:
        return previous
    doc = _project_draft_doc(project_id, payload.episode_id)
    ctx = build_doc_ai_context(
        doc, operation="draft", include_assets=payload.include_assets,
        asset_ids=payload.asset_ids, ref_doc_ids=payload.ref_doc_ids)
    route = text_ai_route(probe_service=True, provider=payload.provider,
                          model=payload.model)
    if route["health_state"] != "ok":
        raise docai.DocAiInvalid(
            f"文本 provider 现在不可用：{route['health_detail']}")
    cost, user_confirmed_cloud = resolve_text_job_cost(
        route, payload, created_by, err_cls=docai.DocAiInvalid)
    prompt, raw_params = docai.build_project_draft_prompt(
        payload.kind, payload.instruction,
        structure_mode=payload.structure_mode,
        ending_mode=payload.ending_mode, context=ctx["text"])
    params = adapt_text_params(route["model"], raw_params)
    errors = adapters.validate_params(route["adapter"], route["model"].code, params)
    if errors:
        raise docai.DocAiInvalid("；".join(errors))

    refs = [{
        "project_draft": True,
        "episode_id": payload.episode_id,
        "doc_kind": payload.kind,
        "structure_mode": payload.structure_mode,
        "ending_mode": payload.ending_mode,
        "include_assets": payload.include_assets,
        "asset_ids": ctx["asset_ids"],
        "ref_doc_ids": ctx["ref_doc_ids"],
        "context_chars": ctx["chars"],
    }]
    return _create_text_job(
        project_id, payload.episode_id, route=route, prompt=prompt, params=params,
        refs=refs, cost=cost, user_confirmed_cloud=user_confirmed_cloud, created_by=created_by,
        identity=identity,
    )


def submit_project_summary_job(project_id: int, payload, created_by: int | None,
                               actor: str) -> sqlite3.Row:
    """把一次故事简介提炼落成 text Job；结果只进预览。"""
    identity = _identity(payload, project_id, created_by, "summary")
    if identity and (previous := identity.existing()) is not None:
        return previous
    prompt, raw_params = docai.build_summary_prompt(payload.content, payload.title)
    route = text_ai_route(probe_service=True)
    if route["health_state"] != "ok":
        raise docai.DocAiInvalid(
            f"文本 provider 现在不可用：{route['health_detail']}")
    cost, user_confirmed_cloud = resolve_text_job_cost(
        route, payload, created_by, err_cls=docai.DocAiInvalid)
    params = adapt_text_params(route["model"], raw_params)
    errors = adapters.validate_params(route["adapter"], route["model"].code, params)
    if errors:
        raise docai.DocAiInvalid("；".join(errors))

    refs = [{
        "project_summary": True,
        "title": payload.title,
        "chars": len(payload.content.strip()),
    }]
    return _create_text_job(
        project_id, None, route=route, prompt=prompt, params=params,
        refs=refs, cost=cost, user_confirmed_cloud=user_confirmed_cloud, created_by=created_by,
        identity=identity,
    )


def submit_doc_ai_job(doc, payload, created_by: int | None, actor: str) -> sqlite3.Row:
    """把一次文档 AI 操作落成一条 text Job。

    Job 里冻结三样东西：拼好的提示词（含选中的原文）、base_version（正文哈希）、
    选区偏移与 apply_mode。应用时只认这份快照，不拿客户端后来传来的新正文。
    """
    identity = _identity(payload, doc["project_id"], created_by, "rewrite", doc["id"])
    if identity and (previous := identity.existing()) is not None:
        return previous
    data, part = _ai_input(doc, payload.operation, payload.scope,
                           payload.start, payload.end, payload.selection_text)
    ctx = build_doc_ai_context(doc, operation=payload.operation, include_assets=payload.include_assets,
                               asset_ids=payload.asset_ids, ref_doc_ids=payload.ref_doc_ids)
    # 按次选型：提交、计价校验、参数适配与落库都走用户选定的那一档；
    # 半边参数或未登记的模型在 text_ai_route 里就抛 DocAiInvalid（422），不回落默认轨。
    route = text_ai_route(probe_service=True, provider=payload.provider, model=payload.model)
    # 健康不过就不建作业：作业一旦落行，成本表里就有一条账单，
    # 而缺密钥这种失败一次请求都不会发出去——那笔钱不该出现在账上。
    if route["health_state"] != "ok":
        raise docai.DocAiInvalid(
            f"文本 provider 现在不可用：{route['health_detail']}")
    cost, user_confirmed_cloud = resolve_text_job_cost(
        route, payload, created_by, err_cls=docai.DocAiInvalid)

    prompt, raw_params = docai.build_prompt(
        payload.operation, doc["title"], data["content"],
        part["text"], payload.instruction, context=ctx["text"])
    params = adapt_text_params(route["model"], raw_params)
    errors = adapters.validate_params(route["adapter"], route["model"].code, params)
    if errors:
        raise docai.DocAiInvalid("；".join(errors))

    refs = [{
        "doc_id": doc["id"],
        "doc_title": doc["title"],
        "include_assets": payload.include_assets,
        "asset_ids": ctx["asset_ids"],
        "ref_doc_ids": ctx["ref_doc_ids"],
        "context_chars": ctx["chars"],
        "operation": payload.operation,
        "operation_label": docai.operation_label(payload.operation),
        "base_version": data["version"],
        "scope": part["scope"],
        "selection_start": part["start"],
        "selection_end": part["end"],
        "apply_mode": part["apply_mode"],
    }]
    return _create_text_job(
        doc["project_id"], doc["episode_id"], route=route, prompt=prompt, params=params,
        refs=refs, cost=cost, user_confirmed_cloud=user_confirmed_cloud, created_by=created_by,
        identity=identity,
    )
