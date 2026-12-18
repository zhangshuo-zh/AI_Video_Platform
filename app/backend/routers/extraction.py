"""文本抽取候选的接口（W13）。

一次抽取仍然是一条 Job：这里只负责把"哪份文档、哪一版"交给 services，
再把候选按人读的形状回给前端。所有候选都必须带原文逐字证据；
确认之前一个字节都不进 asset。
"""
from fastapi import (APIRouter, Depends, HTTPException, Query, Request, Response,
                     status as http_status)

import access
import docai
import extraction
import services
from deps import require_permission
from models import (ExtractAcceptIn, ExtractFileIn, ExtractItemOut, ExtractMergeIn, ExtractRejectIn,
                    ExtractRunOut, ExtractShotImportIn, ExtractShotImportOut,
                    ExtractSubmitIn, ExtractionDecisionOut,
                    ExtractionOptionsOut)
from repositories.documents import documents as docs
from repositories.extraction import runs as extraction_runs
from services.doc_ai import list_text_ai_models
from workspace import PathError

router = APIRouter(prefix="/api", tags=["extraction"])

ITEM_KINDS = ("character", "scene", "prop", "shot")
ITEM_STATUS = ("pending", "accepted", "merged", "rejected")


def _doc(project_id: int, doc_id: int, user, need: str):
    access.ensure(user, project_id, need)
    row = docs.get(doc_id)
    if row is None or row["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="文档不存在")
    return row


def _run(run_id: int, user, need: str = "read"):
    row = extraction_runs.get_run(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="抽取记录不存在")
    access.ensure(user, row["project_id"], need)
    return row


@router.get("/projects/{project_id}/extract/options", response_model=ExtractionOptionsOut)
def extraction_options(project_id: int, doc_id: int,
                       provider: str | None = Query(default=None, max_length=60),
                       model: str | None = Query(default=None, max_length=120),
                       user=Depends(require_permission("doc:read"))) -> dict:
    """弹窗里的计价与健康。只读，不建作业、不花钱。

    provider/model 可按次覆盖默认文本轨；available_models 枚举仓库里全部文本
    模型的报价与健康，is_default 标出当前默认轨（默认轨没配好就空串，不报错）。
    """
    doc = _doc(project_id, doc_id, user, "read")
    try:
        data = services.read_content(doc)
        route = services.text_ai_route(probe_service=True, provider=provider, model=model)
    except (PathError, OSError) as exc:
        raise HTTPException(status_code=422, detail="无法读取抽取原文，请检查文档文件与访问权限") from exc
    except docai.DocAiInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # 默认轨只用来标 is_default：它没配好不该挡住"按次选一个能用的模型"这条路。
    try:
        default_route = services.text_ai_route()
        default_provider = default_route["provider"]
        default_model = default_route["model"].code
    except docai.DocAiInvalid:
        default_provider = default_model = ""
    return {
        "doc_id": doc["id"], "doc_title": doc["title"],
        "episode_id": doc["episode_id"],
        "version": data["version"], "chars": len(data["content"]),
        **services.text_route_pricing(route),
        "estimated_quantity": extraction.estimate_quantity(len(data["content"])),
        # 同样是估算，口径与文档 AI 那处共用一份（`docai.estimate_meta`）：
        # 两处都写着「预计费用」，若一处说了"这是估算"、另一处不说，
        # 用户在两个弹窗里看到的可信度就不一样了。
        **docai.estimate_meta(),
        "prompt_version": extraction.PROMPT_VERSION,
        "health_state": route["health_state"], "health_detail": route["health_detail"],
        "kinds": [{"code": k, "label": extraction.KIND_LABELS[k]} for k in ITEM_KINDS],
        "available_models": list_text_ai_models(default_provider=default_provider,
                                                default_model=default_model),
    }


@router.post("/projects/{project_id}/extract/runs", response_model=ExtractRunOut,
             status_code=http_status.HTTP_202_ACCEPTED)
def submit_extraction(project_id: int, payload: ExtractSubmitIn,
                      user=Depends(require_permission("doc:write"))) -> ExtractRunOut:
    if payload.project_id != project_id:
        raise HTTPException(status_code=422, detail="项目 id 与路径不一致")
    doc = _doc(project_id, payload.doc_id, user, "write")
    try:
        result = services.extraction_submit(doc, payload, user["id"])
    except extraction.ExtractInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except docai.DocAiInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except services.JobInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = services.extraction_view(result["run"], doc)
    out["deduped"] = result["deduped"]
    return ExtractRunOut(**out)


@router.post("/projects/{project_id}/extract/import", response_model=ExtractRunOut)
def import_extraction(project_id: int, payload: ExtractFileIn,
                      user=Depends(require_permission("doc:write"))) -> ExtractRunOut:
    doc = _doc(project_id, payload.doc_id, user, "write")
    try:
        row, reused = services.extraction_import_file(doc, payload, int(user["id"]))
    except services.ExtractConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except extraction.ExtractInvalid as exc:
        raise HTTPException(422, str(exc)) from exc
    return ExtractRunOut(**services.extraction_view(row), deduped=reused)


@router.get("/projects/{project_id}/extract/runs", response_model=list[ExtractRunOut])
def list_extractions(project_id: int, limit: int = Query(30, ge=1), doc_id: int | None = Query(None, ge=1),
                     user=Depends(require_permission("doc:read"))) -> list[ExtractRunOut]:
    access.ensure(user, project_id, "read")
    limit = max(1, min(int(limit), 100))
    runs = extraction_runs.list_runs(project_id, limit, doc_id=doc_id)
    return [ExtractRunOut(**row) for row in services.extraction_views(runs)]


@router.get("/extract/runs/{run_id}", response_model=ExtractRunOut)
def get_extraction(run_id: int,
                   user=Depends(require_permission("doc:read"))) -> ExtractRunOut:
    run = _run(run_id, user, "read")
    return ExtractRunOut(**services.extraction_view(run))


@router.get("/extract/runs/{run_id}/items", response_model=list[ExtractItemOut])
def list_items(run_id: int, kind: str | None = None, status: str | None = None,
               user=Depends(require_permission("doc:read"))) -> list[ExtractItemOut]:
    run = _run(run_id, user, "read")
    if kind and kind not in ITEM_KINDS:
        raise HTTPException(status_code=422, detail="候选类型只认角色／场景／道具／镜头")
    if status and status not in ITEM_STATUS:
        raise HTTPException(status_code=422, detail="候选状态不认识")
    return [ExtractItemOut(**row)
            for row in services.extraction_items(run, kind, status)]


@router.post("/extract/items/{item_id}/accept", response_model=ExtractionDecisionOut)
def accept_item(item_id: int, payload: ExtractAcceptIn,
                user=Depends(require_permission("asset:write"))) -> dict:
    return _decide(item_id, user, lambda: services.extraction_accept(item_id, payload, user))


@router.post("/extract/items/{item_id}/merge", response_model=ExtractionDecisionOut)
def merge_item(item_id: int, payload: ExtractMergeIn,
               user=Depends(require_permission("asset:write"))) -> dict:
    # 全局资产只有管理员能改；先把这一道门过掉，再进事务
    try:
        access.ensure_asset(payload.asset_id, user, "write")
    except HTTPException:
        raise
    return _decide(item_id, user,
                   lambda: services.extraction_merge(item_id, payload.asset_id, user))


@router.post("/extract/items/{item_id}/reject", response_model=ExtractionDecisionOut)
def reject_item(item_id: int, payload: ExtractRejectIn,
                user=Depends(require_permission("doc:write"))) -> dict:
    return _decide(item_id, user,
                   lambda: services.extraction_reject(item_id, payload.reason, user))


def _decide(item_id: int, user, action) -> dict:
    try:
        result = action()
    except services.ExtractMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except services.ExtractConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except extraction.ExtractInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = {"item": services.extraction_item_view(
        extraction_runs.get_item(item_id))}
    if result.get("asset") is not None:
        from models import AssetOut
        out["asset"] = AssetOut.from_row(result["asset"]).model_dump()
    if "reason" in result:
        out["reason"] = result["reason"]
    return out


@router.get("/extract/runs/{run_id}/shots.md")
def export_shots(run_id: int,
                 user=Depends(require_permission("doc:read"))) -> Response:
    """镜头候选只导出 Markdown，不写 shot 表（接口草案的 v1 边界）。"""
    run = _run(run_id, user, "read")
    items = services.extraction_items(run)
    text = extraction.shots_markdown(run["doc_title"], items)
    name = f"shots-run{run_id}.md"
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/extract/runs/{run_id}/shot-matches")
def preview_matches(run_id: int, payload: ExtractShotImportIn,
                    user=Depends(require_permission("doc:write")),
                    _=Depends(require_permission("asset:read"))) -> dict:
    run = _run(run_id, user, "write")
    try:
        return services.asset_import_plan(run_id, run["project_id"], payload)
    except services.ExtractConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/extract/runs/{run_id}/import-shots", response_model=ExtractShotImportOut)
def import_extract_shots(run_id: int, request: Request,
                         payload: ExtractShotImportIn | None = None,
                         user=Depends(require_permission("doc:write"))) -> ExtractShotImportOut:
    """导入选中的镜头候选。未指定 item_ids 时导入整批，并自动匹配资产。"""
    body = payload or ExtractShotImportIn()
    if body.include_dialogue and "audio:write" not in request.state.permissions:
        raise HTTPException(403, "同时登记台词需要音频写权限")
    if body.asset_item_ids and "asset:write" not in request.state.permissions:
        raise HTTPException(403, "一并入库需要资产写权限")
    try:
        out = services.extraction_import_shots(run_id, body, user)
    except services.ExtractConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except services.ExtractMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except extraction.ExtractInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ExtractShotImportOut(**out)

