"""改写、起草及简介的选项查询。"""
import docai
from repositories.content import episodes
from .pricing import text_route_pricing
from .routing import text_ai_route, list_text_ai_models
from .context import _ai_input, _OptionAssets, build_doc_ai_context


def doc_ai_options(doc, operation: str, scope: str, start: int, end: int,
                   selection_text: str = "", *, include_assets: bool = False,
                   ref_doc_ids: list[int] | None = None,
                   asset_ids: list[int] | None = None,
                   provider: str | None = None, model: str | None = None) -> dict:
    """给弹窗的计价与健康。数量按“输入字数 + 输出上限”算，服务端不给猜。

    provider/model 可按次覆盖默认轨（弹窗选型）；available_models 枚举模型仓库
    里全部文本模型，is_default 永远标默认轨，不被本次覆盖顺手改写。
    asset_ids=None 沿用老语义；给了列表（含空）就按精细点选计价。
    """
    info = docai.operation_info(operation)
    _data, part = _ai_input(doc, operation, scope, start, end, selection_text)
    options = _OptionAssets.load(doc)
    ctx = build_doc_ai_context(doc, operation=operation, include_assets=include_assets,
                               asset_ids=asset_ids, ref_doc_ids=ref_doc_ids, options=options)
    route = text_ai_route(probe_service=True, provider=provider, model=model)
    # 默认轨只用来标 is_default：按次覆盖时另取一份默认模型信息（不代连服务），
    # 没覆盖时本次路由就是默认轨，直接复用，不多探一次。
    default_route = text_ai_route(probe_service=False) if (provider or model) else route
    quantity = docai.estimate_quantity(len(part["text"]) + ctx["chars"], info["max_tokens"])
    # 精细点选清单与上下文共用同一排序口径：本集已关联优先、本项目自有优先。
    available_assets = options.cards()
    return {
        "operation": operation,
        "operation_label": info["label"],
        **text_route_pricing(route),
        "max_tokens": info["max_tokens"],
        "chars": len(part["text"]),
        "context_chars": ctx["chars"],
        "context_summary": ctx["summary"],
        "estimated_quantity": quantity,
        # 数量是估算，口径随报价一起下发（见 `docai.estimate_meta` 的注释）
        **docai.estimate_meta(),
        "health_state": route["health_state"],
        "health_detail": route["health_detail"],
        "hint": info["hint"],
        # 可见资产总数（自有＋全局）：与 include_assets 无关，勾选前就要能显示。
        "asset_count": len(available_assets),
        "available_assets": available_assets,
        # 已启用的默认画风词缀数：prompt 模式下前端据此决定要不要展示小勾选。
        "default_affix_count": sum(1 for a in options.affixes
                                   if a["is_default"]),
        "available_models": list_text_ai_models(
            default_provider=default_route["provider"],
            default_model=default_route["model"].code),
    }


def _project_draft_doc(project_id: int, episode_id: int | None) -> dict:
    """项目级起草的虚拟文档：复用资产排序与参考上下文拼装，id=0 不与真实文档冲突。"""
    ep_seq = 0
    if episode_id is not None:
        ep = episodes.get(episode_id)
        if ep is None or ep["project_id"] != project_id:
            raise docai.DocAiInvalid("创作单元不存在或不属于这个项目")
        ep_seq = int(ep["seq"] or 0)
    return {"id": 0, "project_id": project_id, "episode_id": episode_id,
            "episode_seq": ep_seq}


def project_draft_options(project_id: int, *, episode_id: int | None = None,
                          kind: str = "novel", include_assets: bool = False,
                          asset_ids: list[int] | None = None,
                          ref_doc_ids: list[int] | None = None,
                          provider: str | None = None,
                          model: str | None = None) -> dict:
    """项目级起草弹窗的计价、模型/资产清单与上下文摘要。"""
    doc = _project_draft_doc(project_id, episode_id)
    options = _OptionAssets.load(doc)
    ctx = build_doc_ai_context(
        doc, operation="draft", include_assets=include_assets,
        asset_ids=asset_ids, ref_doc_ids=ref_doc_ids, options=options)
    route = text_ai_route(probe_service=True, provider=provider, model=model)
    default_route = text_ai_route(probe_service=False) if (provider or model) else route
    _prompt, params = docai.build_project_draft_prompt(kind, "")
    max_tokens = params["max_tokens"]
    quantity = docai.estimate_quantity(ctx["chars"], max_tokens)
    available_assets = options.cards()
    return {
        **text_route_pricing(route),
        "max_tokens": max_tokens,
        "context_chars": ctx["chars"],
        "context_summary": ctx["summary"],
        "estimated_quantity": quantity,
        **docai.estimate_meta(),
        "health_state": route["health_state"],
        "health_detail": route["health_detail"],
        "asset_count": len(available_assets),
        "available_models": list_text_ai_models(
            default_provider=default_route["provider"],
            default_model=default_route["model"].code),
        "available_assets": available_assets,
        "default_affix_count": sum(
            1 for a in options.affixes if a["is_default"]),
    }


def project_summary_options(chars: int) -> dict:
    """项目故事简介提炼弹窗的计价、模型与健康状态。"""
    route = text_ai_route(probe_service=True)
    effective = min(max(0, int(chars)), docai.SUMMARY_MAX_INPUT_CHARS)
    quantity = docai.estimate_quantity(effective, docai.SUMMARY_MAX_TOKENS)
    return {
        **text_route_pricing(route),
        "max_tokens": docai.SUMMARY_MAX_TOKENS,
        "chars": effective,
        "estimated_quantity": quantity,
        **docai.estimate_meta(),
        "health_state": route["health_state"],
        "health_detail": route["health_detail"],
    }
