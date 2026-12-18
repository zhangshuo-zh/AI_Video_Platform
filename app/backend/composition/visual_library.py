"""从成片报告取证。入库、比较和移除都不更改交付报告，不调用模型。"""
import json

from repositories import visual_samples
from . import quality, visual_evaluation as evaluation
from .service import CompositionConflict, CompositionInvalid


def add(row, user_id, request):
    if evaluation.CATEGORIES.get(request.category, request.code) != request.code:
        raise CompositionInvalid("换装、替换和局部损坏分别对应服装、角色外观和道具")
    report = quality.latest(row)["report"]
    if (not report or report["token"] != request.token or report["errors"]
            or report["truncated"] or not report.get("visual")):
        raise CompositionConflict("请重读本版完整的质检报告")
    frozen = evaluation.capture(report["visual"], request.key, request.asset_id, request.code,
                                row["sha256"], quality.previous_visual(row), row["version"]-1)
    saved = visual_samples.insert(row, user_id, request, frozen)
    if not saved:
        raise CompositionConflict("该检查项已入库或报告已更新。请在样本库核对，改标前先移除旧样本。")
    return {"id": saved, "composition_id": row["id"], "key": request.key, "asset_id": request.asset_id,
            "code": request.code, "truth": request.truth, "category": request.category}


def evaluate(project_id, category=None, code=None, model_key=None, common=False):
    items = []
    models = {}
    for record in visual_samples.samples(project_id, category, code):
        row = dict(record)
        frozen = json.loads(row.pop("evidence_json"))
        model = frozen["pair"]
        models[model["model_key"]] = model["model"]
        if model_key and model_key != model["model_key"]:
            continue
        items.append({**row, **evaluation.evaluate_sample(frozen, row["code"])})
    return dict(project_id=project_id, models=models, **evaluation.compare(items, common))


def remove(project_id, sample_id):
    return visual_samples.remove(project_id, sample_id)
