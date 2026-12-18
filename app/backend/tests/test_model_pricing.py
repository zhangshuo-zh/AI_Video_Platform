"""计价只用现有清单及模拟提交，不访问外部服务。"""
from dataclasses import replace
from decimal import Decimal

import pytest

import adapters
from adapters_pkg.types import ModelSpec, Param, Price
from model_pricing import amount_micros, catalog_price, estimate_for, matches_catalog
from test_generation_steps import _draft


def test_catalog_duration_default_override_and_manual_source():
    spec = next(m for m in adapters.find("video", "cloud", "wan").models if m.code == "wan2.7-t2v")
    low = estimate_for(catalog_price(spec, {}), {})
    assert amount_micros(low) == 3_000_000
    params = {"resolution": "1080P", "duration": 7}
    high = estimate_for(catalog_price(spec, params), params)
    assert amount_micros(high) == 7_000_000
    assert matches_catalog(spec, params, high)
    assert not matches_catalog(spec, params, low)
    assert not matches_catalog(spec, params, high.model_copy(update={"quantity": 1}))
    assert matches_catalog(spec, params, low.model_copy(update={"source": "手工合同估算"}))
    assert catalog_price(spec, {"resolution": "unknown"}) is None


def test_choose_most_specific_price_with_no_arbitrary_ties():
    base = Price(label="通用", amount_micros=5, currency="CNY", unit="image", source="样例")
    match = replace(base, when=(("width", 800),), amount_micros=15)
    spec = ModelSpec("a", "a", params=(Param("width", "int", 800),), prices=(base, match))
    assert catalog_price(spec, {}) == match
    assert catalog_price(spec, {"width": 600}) == base
    assert catalog_price(replace(spec, prices=(match, match)), {}) is None
    assert catalog_price(spec, {}, unit="second") is None
    assert amount_micros(estimate_for(base, {}).model_copy(update={"quantity": Decimal("0.1")})) == 1


@pytest.mark.parametrize(("key", "value", "expected"), [
    ("currency", "CNY", "币种"), ("quantity", 2, "数量"), ("unit_price_micros", 1, "单价"),
])
def test_invalid_cloud_batch_fails_before_any_asset_step(as_role, fresh_project, key, value, expected):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    del body["template"]
    quote = {"quantity": 1, "currency": "USD", "unit": "image", "unit_price_micros": 39000,
             "source": "示例", key: value}
    body["steps"][1].update(execution_mode="cloud", provider_code="gemini", model_code="gemini-2.5-flash-image",
                            estimate=quote, user_confirmed_cloud=True)
    response = client.post(url, json=body)
    assert response.status_code == 422 and expected in response.json()["detail"], response.text
    assert client.get(url).json() == []
    quote[key] = {"currency": "USD", "quantity": 1, "unit_price_micros": 39000}[key]
    assert client.post(url, json=body).status_code == 202
    assert len(client.get(url).json()) == 2
