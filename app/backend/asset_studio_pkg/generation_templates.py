"""可复用的定妆照补视角步骤。预览和落库共用校验，历史只读取冻结后的参数。"""
from __future__ import annotations

import hashlib
import json
from model_pricing import amount_micros, catalog_price, estimate_for

from fastapi import HTTPException

import adapters
from asset_reference_data import image_sha256
from pilots import enabled
from repositories.content import assets
from schemas.assets import AssetGenerationBatchIn, AssetGenerationStepIn, AssetStepPreviewOut
from services.errors import JobInvalid
from services.jobs_pkg.admission import resolve_job_route
from services.jobs_pkg.license_gate import check_model_licenses

VERSION = 1
_STYLES = {"2d": "2D cel-shaded animation", "25d": "2.5D illustrated animation", "3d": "3D animation render"}
_VIEWS = {"侧面90°", "背面180°"}


def cover_reference(project_id: int, asset_id: int) -> tuple[str, str]:
    asset = assets.get(asset_id)
    if asset is None or asset["project_id"] != project_id or asset["kind"] != "character":
        raise HTTPException(422, detail="补视角模板仅用于本项目已保存的角色本体")
    purposes = json.loads(asset["image_purposes"])
    path = next((p for p in json.loads(asset["ref_images"]) if purposes.get(p) == "封面定妆"), "")
    digest = image_sha256(path) if path else None
    if not digest:
        raise HTTPException(409, detail="封面定妆照缺失或不可读，请先更新参考图")
    return path, digest


def _resolve_step(project_id: int, step: AssetGenerationStepIn, style: str) -> AssetGenerationStepIn:
    """锁定实例和清单单张价，保持与实际入队相同的路线、许可及参数白名单。"""
    mode, provider, model = step.execution_mode, step.provider_code, step.model_code
    if step.estimate is not None or step.params.get("workflow_json"):
        raise HTTPException(422, detail="补视角模板只使用内置单图流程及服务端报价")
    try:
        route = resolve_job_route("image", mode, provider, model, engine_instance_id=step.engine_instance_id)
        check_model_licenses(project_id, "image", mode, provider, model, step.params)
    except JobInvalid as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    errors = adapters.validate_params(route["adapter"], model, step.params)
    if errors:
        raise HTTPException(422, detail="；".join(errors))
    estimate = None
    if mode == "cloud":
        spec = next(m for m in route["adapter"].models if m.code == model)
        price = catalog_price(spec, step.params, unit="image")
        if price:
            estimate = estimate_for(price, step.params)
    prompt = f"{step.image_prompt.strip()}, {_STYLES[style]}"
    if len(prompt) > 4000:
        raise HTTPException(422, detail="补视角提示词加上画风后过长")
    return step.model_copy(update={
        "image_prompt": prompt, "estimate": estimate, "label": step.purpose,
        "engine_instance_id": route["instance"]["id"] if route["instance"] else None,
    })


def preview_template(project_id: int, asset, payload: AssetGenerationBatchIn) -> AssetStepPreviewOut:
    if not enabled("generation_steps"):
        raise HTTPException(404, detail="生成步骤模板未开启")
    template = payload.template
    if not template or template.version != VERSION:
        raise HTTPException(409, detail="模板版本已变更，请刷新后重新预览")
    if payload.variant_id is not None:
        raise HTTPException(422, detail="补视角模板仅用于本项目已保存的角色本体")
    path, digest = cover_reference(project_id, asset["id"])
    views = {step.purpose for step in payload.steps}
    if len(views) != len(payload.steps) or not views <= _VIEWS:
        raise HTTPException(422, detail="仅可各选一张侧面或背面")
    costs: dict[str, int] = {}
    steps = []
    unknown = 0
    for step in payload.steps:
        if step.depends_on_first or step.params.get("image") != path:
            raise HTTPException(409, detail="参考图与当前封面定妆不一致，请刷新后重新预览")
        if not step.image_prompt.strip():
            raise HTTPException(422, detail="图像提示词不能为空")
        resolved = _resolve_step(project_id, step, template.style)
        steps.append(resolved)
        if resolved.execution_mode == "cloud":
            if price := resolved.estimate:
                costs[price.currency] = costs.get(price.currency, 0) + amount_micros(price)
            else:
                unknown += 1
    blockers = ["存在未知报价，不能确认云端费用"] if unknown else []
    for currency, amount in costs.items():
        budget = template.budgets_micros.get(currency)
        if budget is None:
            blockers.append(f"请填写 {currency} 预算")
        elif amount > budget:
            blockers.append(f"{currency} 预估费用超过预算")
    receipt = AssetStepPreviewOut(
        template=template, reference_path=path, reference_sha256=digest, job_count=len(steps),
        costs_micros=costs, unknown_count=unknown, blockers=blockers, steps=steps,
    )
    # 用户只在读过预览后确认计费。其余执行输入、预算、项目与请求键全部绑定本次预览。
    data = receipt.model_dump(mode="json", exclude={
        "template": {"preview_digest"}, "steps": {"__all__": {"user_confirmed_cloud"}},
    })
    encoded = json.dumps([project_id, asset["id"], payload.request_key, data], sort_keys=True)
    receipt.template = template.model_copy(update={"preview_digest": hashlib.sha256(encoded.encode()).hexdigest()})
    return receipt


def freeze_entries(project_id: int, asset, payload: AssetGenerationBatchIn) -> list[tuple]:
    preview = preview_template(project_id, asset, payload)
    if not payload.template or payload.template.preview_digest != preview.template.preview_digest:
        raise HTTPException(409, detail="预览已失效，输入、定妆照或价格可能变化，请重新预览")
    if preview.blockers:
        raise HTTPException(422, detail="；".join(preview.blockers))
    entries = []
    for step in preview.steps:
        frozen = step.model_dump(mode="json")
        frozen.update(template=preview.template.model_dump(mode="json"), reference_sha256=preview.reference_sha256)
        entries.append((step.purpose, step.label, False, json.dumps(frozen, ensure_ascii=False)))
    return entries
