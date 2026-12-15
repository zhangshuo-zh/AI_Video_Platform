"""报价口径与云端计费确认。"""
import docai
from models import JobEstimateIn
from types import SimpleNamespace
from ..jobs import _cost_of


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
