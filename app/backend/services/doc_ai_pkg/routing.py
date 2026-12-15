"""文本模型路由、参数与健康状态。"""
import adapters
import docai
import sqlite3
from repositories.providers import providers as provider_repo
from ..errors import NoRoute
from ..providers import resolve_provider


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


def _text_health_row(provider: str, model: str, backend: str, slot: sqlite3.Row | None) -> dict:
    """给 adapters.health 用的配置行：槽位恰好是这家就复用它的 key_env 等配置。

    复用槽位时把 model 换成本次选中的那一档——本地非服务型引擎的健康按
    row['model'] 查运行时四件套，不换就会拿槽位旧档的健康冒充本次选择。
    槽位不是这家（或还没填）时构造兼容 dict：health 只读
    provider/capability/backend/model（云端再经 resolved_key_env 读 key_env），
    密钥回落到清单建议名或 FV_KEY_<PROVIDER>，端点走环境变量默认值。
    """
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
    row = _text_health_row(provider, model, adapter.backend, provider_repo.slot("text", adapter.backend))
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
    spec = next((m for m in adapter.models if m.code == got["model"]), None)
    if spec is None:
        raise docai.DocAiInvalid(
            f"模型 {got['model']} 不在清单里；先到系统设置核对文本槽位")
    price = None
    if got["backend"] == "cloud":
        price = next((p for p in spec.prices if p.unit == "million_token"), None)
        if price is None:
            raise docai.DocAiInvalid(
                f"文本模型 {spec.code} 没有登记百万 token 价格，不能提交计费作业")
        health = adapters.health(got["row"], probe_service=False)
    else:
        health = adapters.health(got["row"], probe_service=False)
        if probe_service and health.get("probe_deferred"):
            health = adapters.health(got["row"], probe_service=True, probe_timeout=3.0)
    return {"row": got["row"], "adapter": adapter, "model": spec,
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
    slots: dict[str, sqlite3.Row | None] = {}
    for adapter in adapters.manifest_adapters():
        if adapter.capability != "text":
            continue
        for m in adapter.models:
            if adapter.backend not in slots:
                slots[adapter.backend] = provider_repo.slot("text", adapter.backend)
            row = _text_health_row(adapter.code, m.code, adapter.backend, slots[adapter.backend])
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
