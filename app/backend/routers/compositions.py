"""成片中心接口（阶段 D）。

权限仍用现有点：读＝`job:read`，发起合成＝`job:submit`（它确实会建一条 Job）。
合成本身由 worker 的子进程跑，接口不在这里等 FFmpeg；这里的 201 只代表
"成片记录与 Job 都已落库"。
"""
import errno
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import (APIRouter, Depends, File, Form, HTTPException, UploadFile,
                     status as http_status)

import access
import jobfiles
from starlette.responses import FileResponse

from composition.media_response import TemporaryMediaResponse
from composition import foley_store
from composition import exporter
from composition import service as composition_service
from composition import subtitles
from composition.subtitles import MAX_SUBTITLE_BYTES
from deps import require_permission
from models import CompositionIn, CompositionOut, SubtitleFileOut
from repositories.compositions import compositions

router = APIRouter(prefix="/api", tags=["compositions"])


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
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
def list_compositions(project_id: int,
                      user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    return [CompositionOut(**row)
            for row in composition_service.list_for_project(project_id)]


@router.post("/projects/{project_id}/compositions",
             response_model=CompositionOut,
             status_code=http_status.HTTP_201_CREATED)
def create_composition(project_id: int, payload: CompositionIn,
                       user=Depends(require_permission("job:submit"))):
    access.ensure(user, project_id, "write")
    view = _wrap(composition_service.create, project_id, payload.episode_id,
                 user["id"], params={
                     "width": payload.width, "height": payload.height,
                     "fps": payload.fps, "mode": payload.mode,
                     "bgm_ducking": payload.bgm_ducking,
                     "foley_revision": payload.foley_revision,
                     "audio_gains_db": (payload.audio_gains_db.model_dump()
                                        if payload.audio_gains_db is not None else None)},
                 idempotency_key=payload.idempotency_key,
                 subtitle_path=payload.subtitle_path)
    return CompositionOut(**view)


@router.get("/compositions/{composition_id}", response_model=CompositionOut)
def get_composition(composition_id: int,
                    user=Depends(require_permission("job:read"))):
    row = compositions.get(composition_id)
    if row is None:
        raise HTTPException(status_code=404, detail="成片记录不存在")
    access.ensure(user, row["project_id"], "read")
    return CompositionOut(**_wrap(composition_service.view, composition_id))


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
# 三条接口都不建库表：字幕是"喂给一次合成的输入文件"，台账语义在时间线快照里
# （发起合成时把路径与字节数冻进 timeline_json），这里只管网上的文件本身。

@router.get("/projects/{project_id}/composition-subtitles",
            response_model=SubtitleFileOut)
def list_subtitles(project_id: int, user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    return _subtitle_out(project_id)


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
    # 保存的返回值（相对路径）不单独回给前端：`_subtitle_out()` 已经把
    # 这一集现有的全部字幕列了一遍，多回一条"刚存的那个"是第二份口径。
    jobfiles.save_subtitle(project_id, content[:MAX_SUBTITLE_BYTES], suffix)
    return _subtitle_out(project_id)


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
def auto_generate_subtitle(project_id: int, episode_id: int,
                           user=Depends(require_permission("job:submit"))):
    """按一集分镜台词与时长自动生成 `.srt` 字幕文件并加入项目字幕清单。"""
    access.ensure(user, project_id, "write")
    try:
        generated_path = subtitles.generate_srt_from_shots(project_id, episode_id)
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
def get_foley(project_id: int, user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    return foley_store.latest(project_id)


@router.put("/projects/{project_id}/foley")
def put_foley(project_id: int, recipe: str = Form(...), stems: list[UploadFile] = File(...),
              user=Depends(require_permission("job:submit"))):
    access.ensure(user, project_id, "write")
    return foley_store.save(project_id, recipe, {file.filename or "": file for file in stems})


@router.get("/projects/{project_id}/foley/{revision}/{track}")
def get_foley_source(project_id: int, revision: str, track: str,
                     user=Depends(require_permission("job:read"))):
    access.ensure(user, project_id, "read")
    if track not in foley_store.SOURCES:
        raise HTTPException(404, "拟音源分轨不存在")
    path = foley_store.revision_dir(project_id, revision) / f"source-{track}.wav"
    if not path.is_file():
        raise HTTPException(404, "拟音源分轨不存在")
    return FileResponse(path, media_type="audio/wav")
