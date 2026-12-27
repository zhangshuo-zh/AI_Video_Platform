"""音频中心接口（W15）。

音频中心不建第二条队列：提交素材时只落一条 job，执行仍由同一个 worker。
这一页负责"这条台词/音乐属于哪一集哪一镜"，以及作业成功后把产物路径抄回来。
"""
from fastapi import APIRouter, Body, Depends, File, HTTPException, Request, Response, UploadFile, status as http_status

import access
import services
from deps import require_permission
from models import (AudioBatchTtsIn, AudioBatchTtsOut, AudioCapabilitiesOut,
                    AudioClipIn, AudioClipOut, AudioClipUpdateIn,
                    AudioLipSyncIn, AudioLipSyncOut)
from models import AudioAuditionIn, AudioDeskOut, AudioMixIn
from repositories.audio import clips, draft_version
from repositories.content import episodes, shots

router = APIRouter(prefix="/api", tags=["audio"])

KINDS = ("dialogue", "narration", "music", "sfx")


def _check_links(project_id: int, episode_id: int | None, shot_id: int | None) -> None:
    if episode_id is not None:
        ep = episodes.get(episode_id)
        if ep is None or ep["project_id"] != project_id:
            raise HTTPException(status_code=422, detail="这一集不属于该项目")
    if shot_id is not None:
        shot = shots.get(shot_id)
        if shot is None or access.project_of("shot", shot_id) != project_id:
            raise HTTPException(status_code=422, detail="这个镜头不属于该项目")
        if episode_id is not None and shot["episode_id"] != episode_id:
            raise HTTPException(status_code=422, detail="这个镜头不在指定的那一集里")


def _clip(clip_id: int, user, need: str = "read"):
    row = clips.get(clip_id)
    if row is None:
        raise HTTPException(status_code=404, detail="音频素材不存在")
    access.ensure(user, row["project_id"], need)
    return row


@router.get("/audio/capabilities", response_model=AudioCapabilitiesOut)
def audio_capabilities(user=Depends(require_permission("audio:read"))) -> dict:
    """音频四类能力的真实状态：能不能提交、缺哪一件、为什么。

    项目无关，所以不带走可见性判断——它只读清单与运行时，不含任何项目内容。
    """
    import production
    return production.audio_status_view()


@router.get("/projects/{project_id}/audio-clips", response_model=list[AudioClipOut])
def list_clips(project_id: int, kind: str | None = None, episode_id: int | None = None,
               user=Depends(require_permission("audio:read"))) -> list[AudioClipOut]:
    access.ensure(user, project_id, "read")
    if kind and kind not in KINDS:
        raise HTTPException(status_code=422, detail="音频类型不认识")
    rows = clips.list(project_id, kind, episode_id)
    return [AudioClipOut(**services.audio_clip_view(services.audio_sync(row)))
            for row in rows]


@router.post("/projects/{project_id}/audio-clips", response_model=AudioClipOut,
             status_code=http_status.HTTP_201_CREATED)
def create_clip(project_id: int, payload: AudioClipIn,
                user=Depends(require_permission("audio:write"))) -> AudioClipOut:
    access.ensure(user, project_id, "write")
    _check_links(project_id, payload.episode_id, payload.shot_id)
    row = clips.create(project_id=project_id, episode_id=payload.episode_id,
                       shot_id=payload.shot_id, kind=payload.kind,
                       speaker=payload.speaker.strip(), text=payload.text.strip(),
                       created_by=user["id"])
    return AudioClipOut(**services.audio_clip_view(row))


@router.patch("/audio-clips/{clip_id}", response_model=AudioClipOut)
def update_clip(clip_id: int, payload: AudioClipUpdateIn,
                user=Depends(require_permission("audio:write"))) -> AudioClipOut:
    row = _clip(clip_id, user, "write")
    if row["status"] in ("queued", "ready"):
        raise HTTPException(status_code=409, detail="作业进行中或已就绪；要改就新建一条")
    if payload.seen_version is not None and payload.seen_version != draft_version(row):
        raise HTTPException(status_code=409, detail="音频草稿已在别处修改，请保留本次输入，刷新后核对")
    updated = clips.update(clip_id, kind=payload.kind, speaker=payload.speaker.strip(),
                           text=payload.text.strip(), notes=payload.notes.strip(), expected=row)
    if updated is None:
        raise HTTPException(status_code=409, detail="音频素材已变化，请刷新后核对")
    return AudioClipOut(**services.audio_clip_view(updated))


@router.post("/audio-clips/{clip_id}/submit", response_model=AudioClipOut,
             status_code=http_status.HTTP_202_ACCEPTED)
def submit_clip(clip_id: int,
                user=Depends(require_permission("audio:write")),
                _job=Depends(require_permission("job:submit"))) -> AudioClipOut:
    row = _clip(clip_id, user, "write")
    if row["status"] in ("queued", "ready"):
        raise HTTPException(status_code=409, detail="这条素材已经在队列里或已就绪")
    try:
        return AudioClipOut(**services.audio_submit(row, user))
    except services.AudioInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/projects/{project_id}/episodes/{episode_id}/audio/batch-tts",
             response_model=AudioBatchTtsOut)
def batch_tts(project_id: int, episode_id: int, payload: AudioBatchTtsIn,
              user=Depends(require_permission("audio:write")),
              _job=Depends(require_permission("job:submit"))) -> AudioBatchTtsOut:
    """按人物档案音色批量配对并生成/派发整集配音素材。"""
    access.ensure(user, project_id, "write")
    try:
        out = services.audio_batch_tts(
            project_id, episode_id, user,
            overwrite_existing=payload.overwrite_existing,
            auto_submit=payload.auto_submit)
    except services.AudioInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AudioBatchTtsOut(**out)


@router.post("/audio-clips/{clip_id}/lip-sync", response_model=AudioLipSyncOut,
             status_code=http_status.HTTP_202_ACCEPTED)
def submit_lip_sync(clip_id: int,
                    payload: AudioLipSyncIn = Body(default_factory=AudioLipSyncIn),
                    user=Depends(require_permission("audio:write")),
                    _job=Depends(require_permission("job:submit"))) -> AudioLipSyncOut:
    """将已就绪台词音频与所属镜头画面联动，提交视频对口型作业到统一队列。"""
    row = _clip(clip_id, user, "write")
    try:
        out = services.audio_lip_sync(
            row, user,
            shot_id=payload.shot_id,
            execution_mode=payload.execution_mode,
            provider_code=payload.provider_code,
            model_code=payload.model_code,
            prompt=payload.prompt,
        )
    except services.AudioInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AudioLipSyncOut(**out)


@router.post("/audio-clips/{clip_id}/upload", response_model=AudioClipOut)
def upload_clip(clip_id: int,
                file: UploadFile = File(...),
                user=Depends(require_permission("audio:write"))) -> AudioClipOut:
    """导入外部生成的音频文件（如 Google Lyria BGM 或外部配音）直接置为就绪。"""
    row = _clip(clip_id, user, "write")
    if row["status"] in ("queued", "ready"):
        raise HTTPException(status_code=409, detail="这条素材已经在队列里或已就绪；要替换请先删除或新建一条")
    try:
        out = services.audio_upload(row, file.file, file.filename, file.content_type)
    except services.AudioInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AudioClipOut(**out)


@router.delete("/audio-clips/{clip_id}", status_code=http_status.HTTP_204_NO_CONTENT)
def delete_clip(clip_id: int,
                user=Depends(require_permission("audio:write"))) -> None:
    row = _clip(clip_id, user, "write")
    clips.delete(clip_id)
    services.cleanup_uploaded_audio(row)


@router.get("/projects/{project_id}/episodes/{episode_id}/audio/desk", response_model=AudioDeskOut,
            dependencies=[Depends(require_permission("doc:read"))])
def desk(project_id: int, episode_id: int, request: Request,
         user=Depends(require_permission("audio:read"))) -> dict:
    access.ensure(user, project_id, "read")
    _check_links(project_id, episode_id, None)
    try:
        return services.audio_overview(project_id, episode_id, request.state.permissions)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.patch("/projects/{project_id}/episodes/{episode_id}/audio/mix", response_model=list[AudioClipOut])
def mix(project_id: int, episode_id: int, payload: AudioMixIn,
        user=Depends(require_permission("audio:write"))) -> list[AudioClipOut]:
    access.ensure(user, project_id, "write")
    _check_links(project_id, episode_id, None)
    if len({c.clip_id for c in payload.changes}) != len(payload.changes):
        raise HTTPException(422, "每条音轨只能指定一次")
    try:
        rows = clips.mix(project_id, episode_id, payload.changes)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return [AudioClipOut(**services.audio_clip_view(row)) for row in rows]


@router.post("/projects/{project_id}/episodes/{episode_id}/audio/audition", response_class=Response,
             dependencies=[Depends(require_permission("doc:read")), Depends(require_permission("job:read"))])
def audition(project_id: int, episode_id: int, payload: AudioAuditionIn, request: Request,
             user=Depends(require_permission("audio:read"))) -> Response:
    access.ensure(user, project_id, "read")
    _check_links(project_id, episode_id, None)
    try:
        data = services.audio_audition(project_id, episode_id, request.state.permissions, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})
