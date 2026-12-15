"""文本任务提交与输入快照。"""
import adapters
import docai
import sqlite3
from repositories.jobs import jobs as job_repo
from .routing import adapt_text_params, text_ai_route
from .pricing import resolve_text_job_cost
from .context import _ai_input, build_doc_ai_context
from .options import _project_draft_doc


def _create_text_job(project_id, episode_id, *, route, prompt, params, refs, cost,
                     user_confirmed_cloud, created_by) -> sqlite3.Row:
    """三个文本入口均在验价和权限检查后调用，保留各自的输入快照。"""
    return job_repo.create({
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
    })


def submit_project_draft_job(project_id: int, payload, created_by: int | None,
                             actor: str) -> sqlite3.Row:
    """把一次项目级起草落成 text Job；此时不创建文档，结果只进预览。"""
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
    )


def submit_project_summary_job(project_id: int, payload, created_by: int | None,
                               actor: str) -> sqlite3.Row:
    """把一次故事简介提炼落成 text Job；结果只进预览。"""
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
    )


def submit_doc_ai_job(doc, payload, created_by: int | None, actor: str) -> sqlite3.Row:
    """把一次文档 AI 操作落成一条 text Job。

    Job 里冻结三样东西：拼好的提示词（含选中的原文）、base_version（正文哈希）、
    选区偏移与 apply_mode。应用时只认这份快照，不拿客户端后来传来的新正文。
    """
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
    )
