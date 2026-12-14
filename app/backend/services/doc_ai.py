import adapters
import docai
import jobfiles
import json
import sqlite3

from collections.abc import Iterable
from config import DOC_MAX_BYTES, LOCK_MINUTES
from models import ASSET_KINDS, JOB_STATUSES, JobEstimateIn
from repositories.content import assets, shots
from repositories.documents import documents
from repositories.knowledge import knowledge
from repositories.jobs import jobs as job_repo
from repositories.providers import providers as provider_repo
from types import SimpleNamespace
from workspace import PathError

from .documents import create_document, read_content, save_content
from .errors import Conflict, DocAiJobMissing, NoRoute
from .jobs import _cost_of, shot_asset_ids
from .knowledge import _json_list
from .providers import resolve_provider


def adapt_text_params(model: adapters.ModelSpec, params: dict) -> dict:
    """按适配器模型参数白名单适配文本生成参数，避免不支持思考开关的模型报 422。"""
    spec = {p.name: p for p in model.params}
    out: dict = {}
    if "max_tokens" in spec and params.get("max_tokens") is not None:
        val = int(params["max_tokens"])
        p = spec["max_tokens"]
        if p.minimum is not None:
            val = max(int(p.minimum), val)
        if p.maximum is not None:
            val = min(int(p.maximum), val)
        out["max_tokens"] = val
    if "temperature" in spec and params.get("temperature") is not None:
        out["temperature"] = params["temperature"]
    if "thinking" in params:
        if "thinking" in spec:
            out["thinking"] = bool(params["thinking"])
        elif "think" in spec:
            out["think"] = bool(params["thinking"])
    return out


def text_route_pricing(route: dict) -> dict:
    """把 text_ai_route() 的路由结果统一转成 options 接口的计价字段。"""
    if route["execution_mode"] == "local":
        return {
            "execution_mode": "local",
            "provider": route["provider"],
            "model": route["model"].code,
            "unit": "million_token",
            "unit_price_micros": 0,
            "currency": "",
            "source": "本地模型（不产生云端费用）",
        }
    price = route["price"]
    return {
        "execution_mode": "cloud",
        "provider": route["provider"],
        "model": route["model"].code,
        "unit": price.unit,
        "unit_price_micros": price.amount_micros,
        "currency": price.currency,
        "source": price.source,
    }


def resolve_text_job_cost(route: dict, payload, created_by: int | None,
                          err_cls=docai.DocAiInvalid) -> tuple[dict, bool]:
    """按执行模式计算文本作业成本并核验云端确认单；返回 (cost_fields, user_confirmed_cloud)。"""
    if route["execution_mode"] == "local":
        cost = _cost_of(
            SimpleNamespace(estimate=None, user_confirmed_cloud=False),
            "local", created_by,
        )
        return cost, False
    price = route["price"]
    estimate = getattr(payload, "estimate", None)
    if not getattr(payload, "user_confirmed_cloud", False):
        raise err_cls("云端文本作业要先确认按供应商计费")
    if estimate is None:
        raise err_cls("云端文本作业必须附带计价确认单")
    if estimate.unit != price.unit:
        raise err_cls(f"计价单位应为 {price.unit}，请刷新计价后重试")
    if estimate.currency != price.currency:
        raise err_cls(f"币种应为 {price.currency}，请刷新计价后重试")
    if estimate.unit_price_micros != price.amount_micros:
        raise err_cls("单价与清单里的官方价不一致，请刷新计价后重试")
    confirmed = JobEstimateIn(
        quantity=estimate.quantity, unit=price.unit,
        unit_price_micros=price.amount_micros, currency=price.currency,
        source=price.source[:200],
    )
    cost = _cost_of(
        SimpleNamespace(estimate=confirmed, user_confirmed_cloud=True),
        "cloud", created_by,
    )
    return cost, True


def _text_health_row(provider: str, model: str, backend: str) -> dict:
    """给 adapters.health 用的配置行：槽位恰好是这家就复用它的 key_env 等配置。

    复用槽位时把 model 换成本次选中的那一档——本地非服务型引擎的健康按
    row['model'] 查运行时四件套，不换就会拿槽位旧档的健康冒充本次选择。
    槽位不是这家（或还没填）时构造兼容 dict：health 只读
    provider/capability/backend/model（云端再经 resolved_key_env 读 key_env），
    密钥回落到清单建议名或 FV_KEY_<PROVIDER>，端点走环境变量默认值。
    """
    slot = provider_repo.slot("text", backend)
    if slot is not None and (slot["provider"] or "").strip().lower() == provider.strip().lower():
        row = dict(slot)
        row["model"] = model
        return row
    return {"provider": provider, "model": model, "backend": backend,
            "capability": "text", "enabled": 1}


def _explicit_text_route(provider: str, model: str, *, probe_service: bool) -> dict:
    """按次指定的文本轨：查适配器 → 验模型 → 计价 → 健康，形状与默认轨完全一致。

    与默认轨同一条纪律：只认清单里登记过的适配器与模型，不拿模型名去猜运行时。
    """
    adapter = (adapters.find("text", "cloud", provider)
               or adapters.find("text", "local", provider))
    if adapter is None:
        raise docai.DocAiInvalid(
            f"provider「{provider}」没有登记文本适配器，平台不会猜它的参数")
    spec = next((m for m in adapter.models if m.code == model), None)
    if spec is None:
        known = "、".join(m.code for m in adapter.models)
        raise docai.DocAiInvalid(
            f"模型 {model} 不在 {provider} 的清单里"
            + (f"；可选：{known}" if known else "（该 provider 还没有登记模型）"))
    row = _text_health_row(provider, model, adapter.backend)
    price = None
    if adapter.backend == "cloud":
        price = next((p for p in spec.prices if p.unit == "million_token"), None)
        if price is None:
            raise docai.DocAiInvalid(
                f"文本模型 {spec.code} 没有登记百万 token 价格，不能提交计费作业")
        health = adapters.health(row, probe_service=False)
    else:
        health = adapters.health(row, probe_service=False)
        if probe_service and health.get("probe_deferred"):
            health = adapters.health(row, probe_service=True, probe_timeout=3.0)
    return {"row": row, "adapter": adapter, "model": spec,
            "price": price, "provider": provider,
            "execution_mode": adapter.backend,
            "health_state": health["state"], "health_detail": health["detail"]}


def text_ai_route(*, probe_service: bool = False,
                  provider: str | None = None, model: str | None = None) -> dict:
    """文本 AI 的唯一路由出口：默认轨 + 清单里的模型/价格 + 健康。

    同时支持云端与已登记的本地模型（如 Ollama）；默认轨没配好就报错，不偷偷换到另一家。
    provider/model 可按次覆盖默认轨（抽取弹窗选型）：必须成对给，只给一个视为
    参数错误；两个都不给时走原有默认轨，行为一字不变。
    """
    provider = (provider or "").strip()
    model = (model or "").strip()
    if provider or model:
        if not provider or not model:
            raise docai.DocAiInvalid("指定模型时需同时提供 provider 与 model")
        return _explicit_text_route(provider, model, probe_service=probe_service)
    try:
        got = resolve_provider("text")
    except NoRoute as exc:
        raise docai.DocAiInvalid(f"文本 AI 路由不可用：{exc}") from exc
    if got["backend"] not in ("cloud", "local"):
        raise docai.DocAiInvalid(f"不支持的文本执行方式：{got['backend']}")
    adapter = got["adapter"]
    model = next((m for m in adapter.models if m.code == got["model"]), None)
    if model is None:
        raise docai.DocAiInvalid(
            f"模型 {got['model']} 不在清单里；先到系统设置核对文本槽位")
    price = None
    if got["backend"] == "cloud":
        price = next((p for p in model.prices if p.unit == "million_token"), None)
        if price is None:
            raise docai.DocAiInvalid(
                f"文本模型 {model.code} 没有登记百万 token 价格，不能提交计费作业")
        health = adapters.health(got["row"], probe_service=False)
    else:
        health = adapters.health(got["row"], probe_service=False)
        if probe_service and health.get("probe_deferred"):
            health = adapters.health(got["row"], probe_service=True, probe_timeout=3.0)
    return {"row": got["row"], "adapter": adapter, "model": model,
            "price": price, "provider": got["provider"],
            "execution_mode": got["backend"],
            "health_state": health["state"], "health_detail": health["detail"]}


def list_text_ai_models(*, default_provider: str = "", default_model: str = "") -> list[dict]:
    """模型仓库里全部文本模型的选型卡片：清单 + 报价 + 健康，供抽取弹窗按次选型。

    统一 probe_service=False：列表不代连本地服务（adapters.health 的默认纪律），
    服务型引擎给 probe_deferred 的 unknown，保证弹窗秒开；现查走显式探测入口。
    排序：默认轨最前，其次健康 ok，其余保持清单顺序（稳定排序不重排同档）。
    """
    cards: list[dict] = []
    for adapter in adapters.manifest_adapters():
        if adapter.capability != "text":
            continue
        for m in adapter.models:
            row = _text_health_row(adapter.code, m.code, adapter.backend)
            health = adapters.health(row, probe_service=False)
            price = next((p for p in m.prices if p.unit == "million_token"), None)
            cards.append({
                "provider": adapter.code,
                "provider_label": getattr(adapter, "label", adapter.code),
                "model": m.code,
                "model_label": getattr(m, "label", m.code),
                "execution_mode": adapter.backend,
                "unit": price.unit if price else "",
                # 清单字段叫 amount_micros；下发给界面与报价接口统一叫 unit_price_micros
                "unit_price_micros": price.amount_micros if price else 0,
                "currency": price.currency if price else "",
                "source": price.source if price else "本地模型（不产生云端费用）",
                "health_state": health["state"],
                "health_detail": health["detail"],
                "is_default": adapter.code == default_provider and m.code == default_model,
            })
    cards.sort(key=lambda c: (not c["is_default"], c["health_state"] != "ok"))
    return cards




def _ai_input(doc, operation: str, scope: str, start: int,
              end: int, selection_text: str) -> tuple[dict, dict]:
    """读盘上正文并收敛范围。所有 AI 入口都先过这一条，口径只有一份。"""
    data = read_content(doc)
    part = docai.resolve_scope(data["content"], operation, scope, start, end,
                               selection_text)
    return data, part




CONTEXT_ASSETS_MAX_CHARS = 2500
CONTEXT_REF_DOC_MAX_CHARS = 3000
CONTEXT_TOTAL_MAX_CHARS = 6000
CONTEXT_MAX_REF_DOCS = 2


def _bounded_lines(header: str, lines: Iterable[str], limit: int) -> tuple[str, int]:
    text = header
    count = 0
    for line in lines:
        room = limit - len(text) - 1
        if room <= 2:  # 至少容纳列表标记与内容
            break
        text += "\n" + line[:room]
        count += 1
    return (text if count else ""), count


def _asset_line(asset) -> str:
    aliases = "、".join(str(a) for a in _json_list(asset["aliases"]) if a)
    name = asset["name"] + (f"（别名：{aliases}）" if aliases else "")
    detail = " / ".join(x for x in (asset["summary"], asset["consistency_prompt"]) if x)
    return f"- [{ASSET_KINDS[asset['kind']]}] {name}" + (f"：{detail}" if detail else "")


def _affix_line(affix) -> str:
    terms = [f"正向：{affix['positive']}"] if affix["positive"] else []
    if affix["negative"]:
        terms.append(f"负向：{affix['negative']}")
    return f"- {affix['name']}" + ("：" + " / ".join(terms) if terms else "")


def _ordered_visible_assets(doc) -> tuple[list, set[int]]:
    """当前文档视角的有序可见资产 ＋ 本集已关联资产 ID 集合。

    排序口径：本集分镜已关联的优先，其次本项目自有，最后全局池；
    稳定排序保住同档内仓储层的 kind/name 顺序。可见清单与分镜关联
    这两次查询收在这一处，上下文拼装与 options 清单共用同一口径。
    """
    project_id = doc["project_id"]
    visible = assets.list_visible(project_id)
    linked: set[int] = set()
    if doc["episode_id"] is not None:
        linked = {aid for shot in shots.list_by_episode(doc["episode_id"])
                  for aid in shot_asset_ids(shot)}
        visible.sort(key=lambda a: (a["id"] not in linked, a["project_id"] != project_id))
    return visible, linked


def build_doc_ai_context(doc, *, include_assets: bool = False,
                         asset_ids: list[int] | None = None,
                         ref_doc_ids: list[int] | None = None, operation: str = "") -> dict:
    ids = list(dict.fromkeys(ref_doc_ids or []))
    if len(ids) > CONTEXT_MAX_REF_DOCS:
        raise docai.DocAiInvalid("最多只能选择 2 篇参考文档")
    if doc["id"] in ids:
        raise docai.DocAiInvalid("不能将当前文档自身作为参考文档")
    project_id = doc["project_id"]
    refs = []
    for rid in ids:
        ref = documents.get(rid) if 0 < rid < 2**63 else None
        if ref is None or ref["project_id"] != project_id:
            raise DocAiJobMissing("参考文档不存在")
        refs.append(ref)

    text = ""
    asset_count = affix_count = 0
    picked_asset_ids: list[int] = []
    # asset_ids=None 是老语义：include_assets 决定带不带全部可见资产；
    # 给了列表（含空列表）就是精细点选：只带选中项，逐项校验可见性。
    if include_assets or asset_ids is not None:
        visible, _linked = _ordered_visible_assets(doc)
        if asset_ids is None:
            chosen = visible
        else:
            picked = list(dict.fromkeys(asset_ids))
            if len(picked) > 50:
                raise docai.DocAiInvalid("最多只能选择 50 项资产")
            visible_map = {a["id"]: a for a in visible}
            if any(aid not in visible_map for aid in picked):
                raise DocAiJobMissing("参考资产不存在")
            chosen = [visible_map[aid] for aid in picked]

        affixes = ""
        if operation == "prompt" and include_assets:
            rows = knowledge.list_affixes(project_id)
            lines = (_affix_line(a) for a in rows if a["is_default"])
            # 两类设定共享预算，有资产时为其保留至少一半空间。
            # 精细点选按选中项判断：空选时画风独享全额预算。
            limit = CONTEXT_ASSETS_MAX_CHARS // 2 if chosen else CONTEXT_ASSETS_MAX_CHARS
            affixes, affix_count = _bounded_lines("【项目默认画风词缀】", lines, limit)
        asset_limit = CONTEXT_ASSETS_MAX_CHARS - (len(affixes) + 2 if affixes else 0)
        asset_text, asset_count = _bounded_lines("【资产设定】", map(_asset_line, chosen), asset_limit)
        text = "\n\n".join(filter(None, (asset_text, affixes)))
        # 只记真正进了提示词的 ID：被预算截断在外的不算“已带入”。
        picked_asset_ids = [a["id"] for a in chosen[:asset_count]]

    included = []
    for ref in refs:
        try:
            body = read_content(ref)["content"].strip()
        except (OSError, PathError, UnicodeError) as err:
            raise Conflict(f"无法读取参考文档《{ref['title']}》，请检查工作区文件或取消引用") from err
        if not body:
            continue
        header = ("\n\n" if text else "") + f"【参考文档：{ref['title']}】\n"
        room = CONTEXT_TOTAL_MAX_CHARS - len(text) - len(header)
        earlier = (ref["episode_id"] is not None and doc["episode_id"] is not None
                   and (ref["episode_seq"] or 0) < (doc["episode_seq"] or 0))
        if len(body) > min(room, CONTEXT_REF_DOC_MAX_CHARS):
            marker = "……（前文省略）\n" if earlier else "\n……（后文省略）"
            take = min(CONTEXT_REF_DOC_MAX_CHARS, room - len(marker))
            if take <= 0:
                continue
            body = marker + body[-take:] if earlier else body[:take] + marker
        text += header + body
        included.append(ref["id"])

    counts = [f"{n} {unit}" for n, unit in (
        (asset_count, "项资产设定"), (affix_count, "项默认画风词缀"),
        (len(included), "篇参考文档")) if n]
    summary = "已带入 " + "、".join(counts) + f"（约 {len(text)} 字）" if text else ""
    return {"text": text, "chars": len(text), "summary": summary, "asset_count": asset_count,
            "affix_count": affix_count, "ref_doc_ids": included, "asset_ids": picked_asset_ids}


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
    ctx = build_doc_ai_context(doc, operation=operation, include_assets=include_assets,
                               asset_ids=asset_ids, ref_doc_ids=ref_doc_ids)
    route = text_ai_route(probe_service=True, provider=provider, model=model)
    # 默认轨只用来标 is_default：按次覆盖时另取一份默认模型信息（不代连服务），
    # 没覆盖时本次路由就是默认轨，直接复用，不多探一次。
    default_route = text_ai_route(probe_service=False) if (provider or model) else route
    quantity = docai.estimate_quantity(len(part["text"]) + ctx["chars"], info["max_tokens"])
    # 精细点选清单与上下文共用同一排序口径：本集已关联优先、本项目自有优先。
    visible, linked = _ordered_visible_assets(doc)
    available_assets = [{
        "id": a["id"], "kind": a["kind"],
        "kind_label": ASSET_KINDS.get(a["kind"], a["kind"]),
        "name": a["name"], "is_linked": a["id"] in linked,
    } for a in visible]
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
        "default_affix_count": sum(1 for a in knowledge.list_affixes(doc["project_id"])
                                   if a["is_default"]),
        "available_models": list_text_ai_models(
            default_provider=default_route["provider"],
            default_model=default_route["model"].code),
    }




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
    return job_repo.create({
        "project_id": doc["project_id"],
        "episode_id": doc["episode_id"],
        "shot_id": None,
        "capability": "text",
        # kind 仍是 text：job.kind 有 CHECK 白名单，不为 W11 重建整张表。
        # “这条 text 作业属于哪份文档”由 input_refs 里的 doc_id/operation 回答。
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




def _ai_ref(job) -> dict:
    try:
        refs = json.loads(job["input_refs_json"] or "[]")
    except (ValueError, TypeError):
        refs = []
    ref = refs[0] if isinstance(refs, list) and refs and isinstance(refs[0], dict) else None
    if not ref or not ref.get("doc_id") or not ref.get("operation") or not ref.get("base_version"):
        raise DocAiJobMissing("这条作业不是文档 AI 操作")
    return ref




def _ai_job_for_doc(doc, job_id: int):
    job = job_repo.get(job_id)
    if job is None:
        raise DocAiJobMissing("AI 作业不存在")
    ref = _ai_ref(job)
    if job["project_id"] != doc["project_id"] or int(ref["doc_id"]) != int(doc["id"]):
        raise DocAiJobMissing("AI 作业不存在")
    return job, ref




def _ai_result_text(job) -> str:
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    if path is None:
        raise docai.DocAiInvalid("作业成功了，但找不到可读的正文产物")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise docai.DocAiInvalid(f"读不到 AI 结果：{exc}") from exc
    if len(text.encode("utf-8")) > DOC_MAX_BYTES:
        raise docai.DocAiInvalid(
            f"AI 结果超过单份正文上限 {DOC_MAX_BYTES // 1024} KB，不能应用")
    return text




def doc_ai_job_view(job) -> dict:
    """提交后回给界面的那份摘要。"""
    ref = _ai_ref(job)
    return {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "operation": ref["operation"],
        "operation_label": ref.get("operation_label")
        or docai.operation_label(ref["operation"]),
        "apply_mode": ref.get("apply_mode", "replace_document"),
        "base_version": ref["base_version"],
        "selection_start": int(ref.get("selection_start") or 0),
        "selection_end": int(ref.get("selection_end") or 0),
        "provider_code": job["provider_code"], "model_code": job["model_code"],
        "error_code": job["error_code"], "error_message": job["error_message"],
    }




def doc_ai_preview(doc, job_id: int) -> dict:
    """作业状态 + “盘上正文 → 应用后正文”的统一 diff。

    文档在 AI 跑的过程中被改过时**不计算 diff、不允许应用**：
    这时按旧偏移拼回去会改错位置，宁可让人重新跑一次。
    """
    job, ref = _ai_job_for_doc(doc, job_id)
    base = read_content(doc)
    out = {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "operation": ref["operation"],
        "operation_label": ref.get("operation_label")
        or docai.operation_label(ref["operation"]),
        "apply_mode": ref.get("apply_mode", "replace_document"),
        "base_version": ref["base_version"], "current_version": base["version"],
        "can_apply": False, "conflict": False,
        "diff": "", "content": "",
        "base_chars": len(base["content"]), "result_chars": 0, "applied_chars": 0,
        "note": "作业还没有成功结束；原文不会变化。",
        "error_code": job["error_code"], "error_message": job["error_message"],
    }
    if job["status"] != "succeeded":
        return out
    if base["version"] != ref["base_version"]:
        out["conflict"] = True
        if ref["operation"] == "scriptify":
            try:
                result = _ai_result_text(job)
                out["content"] = result
                out["result_chars"] = len(result)
                out["note"] = "原文档在运行期间已变动，不能覆盖原文档，但仍可另存为新剧本或复制结果。"
                return out
            except docai.DocAiInvalid:
                pass
        out["note"] = ("文档在 AI 运行期间被改过（版本已变），这次结果不能直接应用；"
                       "原文保持不动，需要的话重新跑一次。")
        return out
    try:
        result = _ai_result_text(job)
        applied = docai.apply_text(base["content"], result,
                                   ref.get("apply_mode", "replace_document"),
                                   int(ref.get("selection_start") or 0),
                                   int(ref.get("selection_end") or 0))
    except docai.DocAiInvalid as exc:
        out["note"] = str(exc)
        return out
    out.update({
        "can_apply": True, "diff": docai.diff_text(base["content"], applied),
        "content": result, "result_chars": len(result),
        "applied_chars": len(applied),
        "note": "版本一致，可以应用；写回时仍然过锁与冲突检查。",
    })
    return out




def apply_doc_ai(doc, job_id: int, actor: str, user_id: int, *,
                 mode: str = "inplace", title: str = "") -> dict:
    """把成功的 AI 结果写回正文（原地保存或另存为新剧本）。写盘、锁、冲突、Git 全部复用 documents 服务。"""
    job, ref = _ai_job_for_doc(doc, job_id)
    if job["status"] != "succeeded":
        raise docai.DocAiInvalid("AI 作业没有成功结束，不能应用")
    if mode == "save_as_script":
        if ref["operation"] != "scriptify":
            raise docai.DocAiInvalid("只有「剧本化」结果支持另存为新剧本")
        result = _ai_result_text(job)
        if not result.strip():
            raise docai.DocAiInvalid("AI 返回了空结果，不能另存")
        new_title = (title or "").strip()[:80] or f"{doc['title']}（剧本）"[:80]
        created = create_document(
            doc["project_id"], doc["episode_id"], "script",
            new_title, result.strip(), actor,
            commit_message=f"AI 剧本化另存：{new_title}（源于《{doc['title']}》作业 #{job['id']}）",
        )
        return {
            "job": job, "ref": ref,
            "saved": {
                "row": created["row"],
                "version": created["version"],
                "commit": created["commit"],
                "changed": True,
            },
            "apply_target": "save_as_script",
            "created": created["row"],
        }
    if mode != "inplace":
        raise docai.DocAiInvalid(f"不支持的应用模式：{mode}")
    base = read_content(doc)
    if base["version"] != ref["base_version"]:
        raise Conflict(
            "文档在 AI 运行期间被改过（版本已变），这次结果不能应用。"
            "原文保持不动；需要的话重新跑一次。", base["version"])
    result = _ai_result_text(job)
    applied = docai.apply_text(base["content"], result,
                               ref.get("apply_mode", "replace_document"),
                               int(ref.get("selection_start") or 0),
                               int(ref.get("selection_end") or 0))
    label = ref.get("operation_label") or docai.operation_label(ref["operation"])
    saved = save_content(
        doc, applied, base["version"], actor, user_id, LOCK_MINUTES,
        commit_message=f"AI {label}：{doc['title']}（作业 #{job['id']}）")
    return {"job": job, "ref": ref, "saved": saved, "apply_target": "inplace"}
