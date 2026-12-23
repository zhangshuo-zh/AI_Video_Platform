"""成片中心接口（阶段 D）。

权限仍用现有点：读＝`job:read`，发起合成＝`job:submit`（它确实会建一条 Job）。
合成本身由 worker 的子进程跑，接口不在这里等 FFmpeg；这里的 201 只代表
"成片记录与 Job 都已落库"。
"""
import errno
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile,
                     status as http_status)

from typing import Annotated, Literal

from pydantic import BaseModel, Field

import access
from fastapi import Path as PathParam
from composition import hand_quality
from repositories import hand_samples
import pilots
import jobfiles
from starlette.responses import FileResponse, Response

from composition.media_response import TemporaryMediaResponse
from composition.visual_regions import Region
from composition import foley_store, quality, visual_report, visual_references, visual_library
from services.asset_vision_transport import _VisionError
from composition import delivery, exporter
from repositories import deliveries
from composition import service as composition_service
from composition import subtitles
from composition.subtitles import MAX_SUBTITLE_BYTES
from deps import require_permission
from models import CompositionIn, CompositionOut, SubtitleFileOut
from repositories.compositions import compositions
from schemas.composition import CutCompareIn

router = APIRouter(prefix="/api", tags=["compositions"])


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except _VisionError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except composition_service.CompositionMissing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except composition_service.CompositionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except composition_service.CompositionInvalid as exc:
        detail = exc.message
        if exc.reasons and exc.reasons != [exc.message]:
            detail = exc.message + " " + "；".join(exc.reasons)
        raise HTTPException(status_code=422, detail=detail) from exc


@router.get("/projects/{project_id}/compositions",
            response_model=list[CompositionOut])
def list_compositions(project_id: int, request_key: str | None = Query(None, min_length=1, max_length=120),
                      user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    if request_key is not None:
        cid = composition_service.submission_id(project_id, user["id"], request_key.strip())
        if not cid:
            return []
        return [CompositionOut(**_wrap(composition_service.view, cid, include_timeline=False))]
    return [CompositionOut(**row)
            for row in composition_service.list_for_project(project_id)]


class QualityConfirmation(BaseModel):
    token: str = Field(min_length=32, max_length=32)
    reason: str = Field(min_length=1, max_length=300)


class VisualTarget(BaseModel):
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    key: str = Field(pattern=r"^[1-9][0-9]{0,8}-[1-9][0-9]{0,8}$")
    model_config = {"extra": "forbid"}


class VisualItem(VisualTarget):
    asset_id: int = Field(strict=True, gt=0)
    code: Literal["face", "outfit", "prop"]


SampleCategory = Literal["general", "wardrobe", "identity", "damage", "occlusion"]


class SampleInput(VisualItem):
    category: SampleCategory
    truth: Literal["risk", "clear", "unclear"]


class VisualFeedback(VisualItem):
    verdict: Literal["angle", "issue", "occluded", "reference", "undo"]
    calibrate: bool = Field(default=False, strict=True)


class VisualCheck(VisualTarget):
    model_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    region: Region | None = None
    adaptive: Literal["start", "supplement"] | None = None
    reference_keys: list[Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]] = Field(
        default_factory=list, max_length=visual_references.MAX_SELECTED)


def _quality_view(request, view):
    return view if "asset:read" in request.state.permissions else visual_report.redact(view)


def _can_check(request):
    return bool({"job:submit", "review:sign"}.intersection(request.state.permissions))


def _quality_row(composition_id, user, need):
    row = compositions.get(composition_id)
    if not row:
        raise HTTPException(404, "成片记录不存在")
    access.ensure(user, row["project_id"], need)
    return row


@router.get("/compositions/{composition_id}/quality")
def quality_report(composition_id: int, request: Request, user=Depends(require_permission("job:read"))):
    return _quality_view(request, _wrap(quality.latest, _quality_row(composition_id, user, "read")))


@router.post("/compositions/{composition_id}/quality")
def inspect_delivery(composition_id: int, request: Request, user=Depends(require_permission("job:read"))):
    if not _can_check(request):
        raise HTTPException(403, "需要提交作业或审核签字权限")
    return _quality_view(request, _wrap(quality.run, _quality_row(composition_id, user, "write"), user["id"]))


@router.get("/compositions/{composition_id}/quality/visual")
def visual_options(composition_id: int, request: Request, user=Depends(require_permission("job:read"))):
    if "asset:read" not in request.state.permissions:
        raise HTTPException(403, "视觉检查需要资产读取权限")
    return _wrap(quality.visual_options, _quality_row(composition_id, user, "read"), _can_check(request))


@router.get("/compositions/{composition_id}/quality/visual/references/{key}")
def reference_options(composition_id: int, key: str, request: Request, response: Response,
                      user=Depends(require_permission("job:read"))):
    if "asset:read" not in request.state.permissions:
        raise HTTPException(403, "查看参考图需要资产读取权限")
    response.headers["Cache-Control"] = "private, no-store"
    return _wrap(quality.reference_options, _quality_row(composition_id, user, "read"), key)


@router.post("/compositions/{composition_id}/quality/visual")
def visual_check(composition_id: int, payload: VisualCheck, request: Request,
                 user=Depends(require_permission("job:read"))):
    if not _can_check(request) or "asset:read" not in request.state.permissions:
        raise HTTPException(403, "需要资产读取权限及提交作业或审核签字权限")
    return _wrap(quality.inspect_group, _quality_row(composition_id, user, "write"), user["id"],
                 payload.token, payload.key, payload.model_key, payload.reference_keys, payload.region, payload.adaptive)


@router.post("/compositions/{composition_id}/quality/visual/feedback")
def visual_feedback(composition_id: int, payload: VisualFeedback, request: Request,
                    user=Depends(require_permission("review:sign"))):
    if not {"job:read", "asset:read"}.issubset(request.state.permissions):
        raise HTTPException(403, "逐项复核需要作业和资产读取权限")
    return _wrap(quality.review_item, _quality_row(composition_id, user, "write"), user["id"], payload)


def _require_sample(request, write=False):
    permissions = {"asset:read", "job:read"}
    if write:
        permissions.add("review:sign")
    if not permissions.issubset(request.state.permissions):
        raise HTTPException(403, "样本库需要作业、资产读取权限，维护另需审核签字权限")


@router.post("/compositions/{composition_id}/quality/visual/samples")
def collect_sample(composition_id: int, payload: SampleInput, request: Request,
                   user=Depends(require_permission("review:sign"))):
    _require_sample(request, write=True)
    return _wrap(visual_library.add, _quality_row(composition_id, user, "write"), user["id"], payload)


@router.get("/projects/{project_id}/quality/samples")
def sample_library(project_id: int, request: Request, response: Response, category: SampleCategory | None = None,
                   code: Literal["face", "outfit", "prop"] | None = None, common: bool = False,
                   model_key: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
                   user=Depends(require_permission("job:read"))):
    _require_sample(request)
    access.ensure(user, project_id, "read")
    response.headers["Cache-Control"] = "private, no-store"
    return visual_library.evaluate(project_id, category, code, model_key, common)


@router.delete("/projects/{project_id}/quality/samples/{sample_id}")
def remove_sample(project_id: int, sample_id: int, request: Request, user=Depends(require_permission("review:sign"))):
    _require_sample(request, write=True)
    access.ensure(user, project_id, "write")
    if not visual_library.remove(project_id, sample_id):
        raise HTTPException(404, "样本不存在或已移除")
    return {"removed": sample_id}


HandId = Annotated[int, PathParam(gt=0, le=2**63-1)]
HandReuse = Annotated[int | None, Form(gt=0, le=2**63-1)]


def _hand_access(project_id, user, request, write=False):
    _require_sample(request, write=write)
    access.ensure(user, project_id, "write" if write else "read")


def _hand_call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects/{project_id}/quality/hand-samples")
def hand_library(project_id: HandId, request: Request, response: Response,
                 user=Depends(require_permission("job:read"))):
    _hand_access(project_id, user, request)
    response.headers["Cache-Control"] = "private, no-store"
    return dict(items=hand_samples.list_for(project_id))


@router.get("/projects/{project_id}/quality/hand-samples/{key}/{kind}")
def hand_image(project_id: HandId, key: HandId, kind: Literal["source", "focus", "proposal"],
               request: Request, user=Depends(require_permission("job:read"))):
    _hand_access(project_id, user, request)
    row = hand_samples.get(project_id, key)
    if not row or not row[kind]:
        raise HTTPException(404, "手部样本图不存在")
    return Response(row[kind], media_type="image/png",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/projects/{project_id}/quality/hand-samples")
def record_hand(project_id: HandId, request: Request, file: UploadFile,
                title: Annotated[str, Form(min_length=1, max_length=100)],
                focus: UploadFile | None = None, reference: UploadFile | None = None,
                reuse: HandReuse = None, user=Depends(require_permission("review:sign"))):
    _hand_access(project_id, user, request, True)
    key = _hand_call(hand_quality.record, project_id, user, title, file, focus, reference, reuse)
    return dict(id=key)


@router.delete("/projects/{project_id}/quality/hand-samples/{key}")
def remove_hand(project_id: HandId, key: HandId, request: Request,
                user=Depends(require_permission("review:sign"))):
    _hand_access(project_id, user, request, True)
    if not hand_samples.remove(project_id, key):
        raise HTTPException(404, "手部样本不存在")
    return dict(removed=key)


@router.post("/projects/{project_id}/quality/hand-check")
def check_hands(project_id: HandId, request: Request, file: UploadFile, response: Response,
                reference: UploadFile | None = None, reuse: HandReuse = None,
                user=Depends(require_permission("review:sign"))):
    _hand_access(project_id, user, request, True)
    response.headers["Cache-Control"] = "private, no-store"
    return _hand_call(hand_quality.check_video, project_id, user, file, reference, reuse)


@router.post("/compositions/{composition_id}/quality/confirm")
def confirm_delivery(composition_id: int, payload: QualityConfirmation, request: Request,
                     user=Depends(require_permission("review:sign"))):
    if "job:read" not in request.state.permissions:
        raise HTTPException(403, "需要作业读取权限")
    return _wrap(quality.confirm, _quality_row(composition_id, user, "write"), user["id"],
                 payload.token, payload.reason, asset_read="asset:read" in request.state.permissions)


def _composition_detail(view: dict, request: Request) -> CompositionOut:
    """新建、同键重放和查看历史共用同一读权限。旧成片不从当前分镜反推资产。"""
    if "review:read" not in request.state.permissions or not pilots.enabled("review_issues"):
        view.get("timeline", {}).pop("rework", None)
    if "asset:read" not in request.state.permissions:
        for shot in view.get("timeline", {}).get("shots", []):
            shot.pop("continuity_assets", None)
    return CompositionOut(**view)


def _options(payload: CompositionIn) -> dict:
    # 副本仅用用户显式修改的参数覆盖历史混音、帧率与分辨率。
    options = payload.model_dump(exclude={"episode_id", "subtitle_path", "idempotency_key"})
    for key in ("force_full", "expected_timeline", "sidecar_path"):
        if not options.get(key):
            options.pop(key, None)
    if not payload.rework:
        options.pop("rework", None)
    if payload.cut_copy:
        options = {k: v for k, v in options.items() if k in payload.model_fields_set}
    return options


@router.post("/projects/{project_id}/composition-plan")
def composition_plan(project_id: int, payload: CompositionIn, request: Request,
                     user=Depends(require_permission("job:read"))) -> dict:
    """冻结前只读试算，返回范围与快照摘要，避免直接暴露文件路径。"""
    from composition.incremental import forecast
    from composition.versions import draft_digest

    access.ensure(user, project_id, "read")
    if payload.rework and (not pilots.enabled("review_issues") or "review:read" not in request.state.permissions):
        raise HTTPException(403, "需要审核问题的读取权限")
    _, timeline, params = _wrap(composition_service.prepare_composition, project_id, payload.episode_id,
                                params=_options(payload), subtitle_path=payload.subtitle_path)
    return {"digest": draft_digest(timeline, params), "render": forecast(timeline, params),
            "duration_ms": timeline["total_duration_ms"], "shots": len(timeline["shots"]),
            "width": params["width"], "height": params["height"], "fps": params["fps"],
            "audio": len(timeline.get("audio", [])),
            "titles": "burn" if timeline.get("subtitles") else "package" if timeline.get("draft_srt") else "none"}


@router.post("/projects/{project_id}/compositions",
             response_model=CompositionOut,
             status_code=http_status.HTTP_201_CREATED)
def create_composition(project_id: int, payload: CompositionIn, request: Request,
                       user=Depends(require_permission("job:submit"))):
    access.ensure(user, project_id, "write")
    if payload.rework and (not pilots.enabled("review_issues")
                           or not {"review:read", "job:read"}.issubset(request.state.permissions)):
        raise HTTPException(403, "请先开启画面问题并确认审核与作业读取权限")
    view = _wrap(composition_service.create, project_id, payload.episode_id,
                 user["id"], params=_options(payload),
                 idempotency_key=payload.idempotency_key,
                 subtitle_path=payload.subtitle_path)
    return _composition_detail(view, request)


@router.get("/compositions/{composition_id}", response_model=CompositionOut)
def get_composition(composition_id: int, request: Request,
                    user=Depends(require_permission("job:read"))):
    row = compositions.get(composition_id)
    if row is None:
        raise HTTPException(status_code=404, detail="成片记录不存在")
    access.ensure(user, row["project_id"], "read")
    return _composition_detail(_wrap(composition_service.view, composition_id), request)


@router.post("/compositions/{composition_id}/compare")
def compare_composition(composition_id: int, payload: CutCompareIn,
                        user=Depends(require_permission("job:read"))) -> dict:
    """比较历史版、工作版或编辑中的副本。只读，不排队。"""
    from composition.versions import difference, draft_digest, signed

    row = compositions.get(composition_id)
    if row is None:
        raise HTTPException(404, "成片记录不存在")
    pid, eid = row["project_id"], row["episode_id"]
    access.ensure(user, pid, "read")
    before, params = json.loads(row["timeline_json"]), json.loads(row["params_json"])
    result = {"signed": signed(row), "version": row["version"], "blocking": []}
    if payload.other_id:
        other = compositions.get(payload.other_id)
        if not other or other["project_id"] != pid or other["episode_id"] != eid:
            raise HTTPException(404, "本集找不到该版本")
        after, new_params = json.loads(other["timeline_json"]), json.loads(other["params_json"])
    else:
        form = payload.draft
        if form and (form.episode_id != eid or not form.cut_copy or form.cut_copy.base_id != composition_id):
            raise HTTPException(422, "副本与本集成片不匹配")
        try:
            _, after, new_params = composition_service.prepare_composition(
                pid, eid, params=_options(form) if form else None,
                subtitle_path=form.subtitle_path if form else None)
        except composition_service.CompositionInvalid as exc:
            return {**result, "blocking": exc.reasons or [exc.message]}
    if not before.get("shots") or not after.get("shots"):
        raise HTTPException(422, "该历史版本缺少镜头快照")
    return {**result, "digest": draft_digest(after, new_params), **difference(before, after, params, new_params)}


@router.get("/compositions/{composition_id}/delivery")
def delivery_desk(composition_id: int, user=Depends(require_permission("job:read"))):
    return _wrap(delivery.desk, _quality_row(composition_id, user, "read"))


@router.post("/compositions/{composition_id}/deliveries")
def make_delivery(composition_id: int, payload: delivery.DeliveryRequest, request: Request,
                  user=Depends(require_permission("job:read"))):
    if not _can_check(request):
        raise HTTPException(403, "需要提交作业或审核签字权限")
    row = _quality_row(composition_id, user, "write")
    permission = "job:submit" if "job:submit" in request.state.permissions else "review:sign"
    try:
        return _wrap(delivery.create, row, payload, user["id"], permission)
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "交付空间不足，请减少导出规格或释放空间") from exc
        raise HTTPException(409, "无法写入交付目录，请检查文件和存储") from exc


@router.get("/deliveries/{package_id}/package.zip")
def download_delivery(package_id: int, user=Depends(require_permission("job:read"))):
    package = deliveries.get(package_id)
    if not package:
        raise HTTPException(404, "交付包不存在")
    row = _quality_row(package["composition_id"], user, "read")
    if package["project_id"] != row["project_id"] or package["episode_id"] != row["episode_id"]:
        raise HTTPException(404, "交付包不存在")
    path, name = _wrap(delivery.download, package, row)
    return FileResponse(path, media_type="application/zip", filename=name,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


_export_slots = BoundedSemaphore(2)


@router.get("/compositions/{composition_id}/export-bundle.zip")
def export_composition_bundle(composition_id: int,
                              user=Depends(require_permission("job:read"))):
    """一键导出剪映草稿（draft_content.json）、FCPXML 与标准化素材包的 ZIP 压缩包。"""
    row = compositions.get(composition_id)
    if row is None:
        raise HTTPException(status_code=404, detail="成片记录不存在")
    access.ensure(user, row["project_id"], "read")
    if not _export_slots.acquire(blocking=False):
        raise HTTPException(429, "工程包导出繁忙，请稍后重试")
    with ExitStack() as lifetime:
        lifetime.callback(_export_slots.release)
        try:
            folder = lifetime.enter_context(TemporaryDirectory(prefix="fv-export-"))
            path = Path(folder) / "bundle.zip"
            filename = _wrap(exporter.build_export_bundle_zip, composition_id, path)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise HTTPException(507, "工程包临时空间不足") from exc
            raise
        return TemporaryMediaResponse(path, lifetime, media_type="application/zip", filename=filename)


# ---------- 字幕（烧进画面的那一路输入） ----------
#
# 字幕接口都不建库表：字幕是"喂给一次合成的输入文件"，台账语义在时间线快照里
# （发起合成时把路径与字节数冻进 timeline_json），这里只管网上的文件本身。

@router.get("/projects/{project_id}/composition-subtitles",
            response_model=SubtitleFileOut)
def list_subtitles(project_id: int, user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    return _subtitle_out(project_id)


@router.get("/projects/{project_id}/composition-subtitles/download", response_class=Response)
def download_subtitle(project_id: int, path: str, user=Depends(require_permission("job:read")), cues: bool = False):
    """独立下载本项目 SRT/VTT，无需本机 FFmpeg 具备字幕烧录能力。"""
    access.ensure(user, project_id, "read")
    if cues:
        from fastapi.responses import JSONResponse

        try:
            return JSONResponse({"cues": subtitles.project_cues(project_id, path)}, headers={"Cache-Control": "no-store"})
        except subtitles.SubtitleInvalid as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
    target = jobfiles.resolve_subtitle(project_id, path)
    if target is None or jobfiles.relative(target) != f"subtitles/{project_id}/{target.name}":
        raise HTTPException(status_code=404, detail="这份字幕不在了")
    try:
        content, suffix = subtitles.read_checked(target)
    except subtitles.SubtitleInvalid as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    filename = f"subtitle-{project_id}-{target.stem[:8]}" if target.stem.isalnum() and target.stem.isascii() else "subtitle"
    return Response(content, media_type="application/x-subrip" if suffix == ".srt" else "text/vtt",
                    headers={"Content-Disposition": f'attachment; filename="{filename}{suffix}"',
                             "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.post("/projects/{project_id}/composition-subtitles",
             response_model=SubtitleFileOut,
             status_code=http_status.HTTP_201_CREATED)
def upload_subtitle(project_id: int, file: UploadFile = File(...),
                    user=Depends(require_permission("job:submit"))):
    # `def` 而不是 `async def`（2026-11-08，P1）：读完之后 `subtitles.check`
    # 校验与 `jobfiles.save_subtitle` 写盘都是同步阻塞，压在事件循环上会让
    # 同时其它请求排队。丢给线程池与平台其余端点保持一致。
    access.ensure(user, project_id, "write")
    content = file.file.read(MAX_SUBTITLE_BYTES + 1)
    try:
        suffix = subtitles.check(file.filename or "", content)
    except subtitles.SubtitleInvalid as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    saved = jobfiles.save_subtitle(project_id, content[:MAX_SUBTITLE_BYTES], suffix)
    return _subtitle_out(project_id).model_copy(update={"generated_path": saved})


@router.delete("/projects/{project_id}/composition-subtitles",
               response_model=SubtitleFileOut)
def delete_subtitle(project_id: int, path: str,
                    user=Depends(require_permission("job:submit"))):
    access.ensure(user, project_id, "write")
    target = jobfiles.resolve_subtitle(project_id, path)
    if target is None:
        raise HTTPException(status_code=404, detail="这份字幕不在了")
    target.unlink()
    return _subtitle_out(project_id)


@router.post("/projects/{project_id}/episodes/{episode_id}/composition-subtitles/auto",
             response_model=SubtitleFileOut,
             status_code=http_status.HTTP_201_CREATED)
def auto_generate_subtitle(project_id: int, episode_id: int, fill_missing: bool = True,
                           user=Depends(require_permission("job:submit"))):
    """按一集分镜台词与时长自动生成 `.srt` 字幕文件并加入项目字幕清单。"""
    access.ensure(user, project_id, "write")
    try:
        generated_path = subtitles.generate_srt_from_shots(project_id, episode_id, fill_missing=fill_missing)
    except subtitles.SubtitleInvalid as exc:
        raise HTTPException(status_code=422, detail=exc.message) from exc
    out = _subtitle_out(project_id)
    return out.model_copy(update={"generated_path": generated_path})


def _subtitle_out(project_id: int) -> SubtitleFileOut:
    """把"有哪些字幕"和"这台机器烧不烧得动"一起给界面。

    两件事必须同时到：只看文件会把输入框点亮，等人选好再吃一句 422；
    只看能力又让人不知道该传什么。
    """
    avail = subtitles.availability()
    return SubtitleFileOut(items=jobfiles.list_subtitles(project_id),
                           subtitle_supported=avail["supported"],
                           ffmpeg_hint=avail["hint"])


@router.post("/projects/{project_id}/foley-preview")
def preview_foley(project_id: int, video: UploadFile = File(...), audio: UploadFile = File(...),
                  user=Depends(require_permission("job:submit"))):
    from composition.foley_mux import mux

    access.ensure(user, project_id, "write")
    return mux(video, audio)


@router.get("/projects/{project_id}/foley")
def get_foley(project_id: int, catalog: bool = False, revision: str | None = None,
              user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    if catalog:
        return foley_store.catalog(project_id)
    if revision is not None:
        return foley_store.read(project_id, revision)
    return foley_store.latest(project_id)


@router.put("/projects/{project_id}/foley")
def put_foley(project_id: int, recipe: str = Form(...), stems: list[UploadFile] = File(...),
              user=Depends(require_permission("job:submit"))):
    access.ensure(user, project_id, "write")
    files = {file.filename or "": file for file in stems}
    if len(files) != len(stems):
        raise HTTPException(422, "拟音分轨名称重复")
    return foley_store.save(project_id, recipe, files)


@router.get("/projects/{project_id}/foley/{revision}/{track}")
def get_foley_source(project_id: int, revision: str, track: str,
                     user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    if track not in foley_store.read(project_id, revision)["recipe"]["tracks"]:
        raise HTTPException(404, "拟音源分轨不存在")
    path = foley_store.revision_dir(project_id, revision) / f"source-{track}.wav"
    if not path.is_file():
        raise HTTPException(404, "拟音源分轨不存在")
    return FileResponse(path, media_type="audio/wav")
