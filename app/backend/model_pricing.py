"""给生成、资产模板和智能体计划选择清单价。手填估算与清单报价分开处理。"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from adapters_pkg.types import ModelSpec, Price
from schemas.jobs import JobEstimateIn


def catalog_price(spec: ModelSpec | None, params: dict, *, unit: str | None = None) -> Price | None:
    """显式规格优先于通用价，同等精确的多项报价不代选。"""
    if spec is None:
        return None
    values = {p.name: p.default for p in spec.params}
    values.update(params)
    matches = [price for price in spec.prices if (unit is None or unit == price.unit)
               and all(values.get(k) == v for k, v in price.when)]
    if not matches:
        return None
    rank = max(len(p.when) for p in matches)
    best = [p for p in matches if len(p.when) == rank]
    return best[0] if len(best) == 1 else None


def estimate_for(price: Price, params: dict) -> JobEstimateIn:
    quantity = params.get("duration", price.default_quantity) if price.unit == "second" else price.default_quantity
    return JobEstimateIn(quantity=Decimal(str(quantity)), unit=price.unit,
                         currency=price.currency, unit_price_micros=price.amount_micros, source=price.source)


def amount_micros(estimate: JobEstimateIn) -> int:
    return int((estimate.quantity * Decimal(estimate.unit_price_micros)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def matches_catalog(spec: ModelSpec | None, params: dict, submitted: JobEstimateIn) -> bool:
    """通用生成允许自填来源。使用清单原出处时，报价须与有效档位相符。"""
    if spec is None or not any(p.source == submitted.source.strip() for p in spec.prices):
        return True
    price = catalog_price(spec, params, unit=submitted.unit)
    if not price or (submitted.currency, submitted.unit_price_micros, submitted.source.strip()) != (
            price.currency, price.amount_micros, price.source):
        return False
    return price.unit != "second" or submitted.quantity == estimate_for(price, params).quantity
