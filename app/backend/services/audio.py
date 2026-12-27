import adapters
import json
import logging
import os
import uuid
from typing import BinaryIO

from fastapi import HTTPException

from config import FILES_DIR
from db import transaction
from dialogue import dialogue_line
from media_upload import MediaCopy
from paths import resolve_uploaded_audio
from repositories.audio import clips, draft_version
from repositories.content import assets, episodes, profiles, shots
from repositories.jobs import jobs as job_repo
from types import SimpleNamespace

from .asset_matching import AssetIndex
from .errors import AudioInvalid, JobInvalid, NoRoute
from .jobs import prepare_job, shot_asset_ids, submit_job
from .media_selection import input_media_path, shot_input
from .providers import resolve_provider


_LOG = logging.getLogger(__name__)


AUDIO_KINDS = {"dialogue": "台词", "narration": "旁白",
               "music": "音乐", "sfx": "音效"}


AUDIO_STATUS = {"draft": "草稿", "queued": "排队中",
                "ready": "已就绪", "failed": "失败"}




def audio_clip_view(row) -> dict:
    index = None
    if row["job_id"] and row["path"]:
        try:
            paths = json.loads(row["job_paths"] or "[]")
            if isinstance(paths, list):
                index = paths.index(row["path"])
        except (ValueError, AttributeError, TypeError):
            pass
    try:
        timestamps = json.loads(row["timestamps_json"] or "[]")
    except ValueError:
        timestamps = []
    try:
        visemes = json.loads(row["viseme_json"] or "[]")
    except ValueError:
        visemes = []
    return {
        "id": row["id"], "project_id": row["project_id"],
        "episode_id": row["episode_id"], "episode_seq": row["episode_seq"],
        "episode_title": row["episode_title"], "shot_id": row["shot_id"],
        "shot_seq": row["shot_seq"], "kind": row["kind"],
        "kind_label": AUDIO_KINDS.get(row["kind"], row["kind"]),
        "draft_version": draft_version(row),
        "speaker": row["speaker"], "text": row["text"],
        "status": row["status"],
        "status_label": AUDIO_STATUS.get(row["status"], row["status"]),
        "mix_enabled": bool(row["mix_enabled"]), "offset_ms": row["offset_ms"],
        "mix_revision": row["mix_revision"], "clip_gain_db": row["clip_gain_db"],
        "artifact_index": index,
        "path": row["path"], "duration_ms": row["duration_ms"],
        "timestamps": timestamps, "visemes": visemes,
        "job_id": row["job_id"], "job_status": row["job_status"],
        "job_error": row["job_error"], "notes": row["notes"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }




def audio_sync(clip):
    """作业终态后把产物路径抄回素材。

    只在 queued 时同步一次；失败保留原因，成功就 ready。
    时长与字级时间戳只有真适配器能写，这一包不伪造。
    """
    if clip["status"] != "queued" or clip["job_id"] is None:
        return clip
    if clip["job_status"] == "succeeded":
        job = job_repo.get(clip["job_id"])
        path = None
        if job is not None:
            try:
                paths = json.loads(job["result_paths_json"] or "[]")
            except ValueError:
                paths = []
            if isinstance(paths, list) and len(paths) == 1:
                path = paths[0]
            elif isinstance(paths, list) and paths:
                # 回执可同时包含时间戳、日志和多个候选。未明确选片前保留关联，
                # 待审核中心选定一件后下次读取即可入轨，无须再次生成。
                path = input_media_path(job)
                if not path:
                    return {**dict(clip), "job_error": "请核对音频作业的产物，在审核中心选定一件可用音频"}
        if path is None:
            # 作业报成功但产物路径抄不到（job 行已被收掉／result_paths_json 是空的）：
            # 原来这一格照样写 ready，于是界面上出现一条"状态=已就绪、path=null"的
            # 素材——点它什么也不会发生。"没拿到的东西不假装拿到"是这套平台的红线，
            # 所以这里落 failed 并把原因说清，宁可让人重跑一次。
            clips.finish(clip["id"], status="failed", path=None, duration_ms=None, expected_job_id=clip["job_id"])
            return clips.get(clip["id"]) or clip
        clips.finish(clip["id"], status="ready", path=path,
                     duration_ms=clip["duration_ms"], expected_job_id=clip["job_id"])
    elif clip["job_status"] in ("failed", "cancelled"):
        clips.finish(clip["id"], status="failed", path=None,
                     duration_ms=None, expected_job_id=clip["job_id"])
    # needs_attention 不落到上面任何一档：素材的 status 只有
    # draft|queued|ready|failed 四个取值（0019 的 CHECK），而"待核对"既不是失败
    # 也不是就绪。硬塞成 failed 是替人下结论，塞成 ready 是撒谎，所以留 queued，
    # 由音频中心那一列直接把作业状态念出来（audio_clip_view 带 job_status）。
    return clips.get(clip["id"]) or clip




def _character_index(project_id: int) -> tuple[dict[str, dict], dict[int, dict]]:
    """构造本项目可见角色的「名/别名 -> 音色档案」与「asset_id -> 音色档案」索引。"""
    by_name: dict[str, dict] = {}
    by_id: dict[int, dict] = {}
    rows = assets.list_visible(project_id, kind="character")
    index = AssetIndex(rows)
    voices = profiles.voices(project_id)
    for arow in rows:
        aid = int(arow["id"])
        prof = voices.get(aid, {})
        asset_name = str(arow["name"] or "").strip()
        cfg: dict = {
            "asset_id": aid,
            "asset_name": asset_name, "shared": arow["project_id"] is None,
            "tts_voice": str(prof.get("tts_voice") or "").strip(),
            "tts_rate": float(prof.get("tts_rate") or 1.0),
            "tts_mood": str(prof.get("tts_mood") or "").strip(),
        }
        by_id[aid] = cfg
    for token, candidates in index.words.items():
        choices = index.choices(token)
        chosen = by_id[choices[0]["id"]] if len(choices) == 1 else {}
        by_name[token] = {**chosen, "candidate_ids": [candidate["id"] for candidate in candidates]}
    return by_name, by_id


def _resolve_character_voice(project_id: int, speaker: str, shot_id: int | None,
                             *, by_name: dict[str, dict] | None = None,
                             by_id: dict[int, dict] | None = None, shot_row=None) -> tuple[str, dict]:
    if by_name is None or by_id is None:
        by_name, by_id = _character_index(project_id)
    spk = (speaker or "").strip()
    match = by_name.get(spk.lower(), {})
    ids = match.get("candidate_ids", [])
    if shot_id is not None and (not spk or len(ids) > 1):
        shot = shot_row if shot_row is not None else shots.get(int(shot_id))
        if shot is not None:
            bound = shot_asset_ids(shot).intersection(ids if spk else by_id)
            if len(bound) == 1:
                cfg = by_id[next(iter(bound))]
                return spk or cfg["asset_name"], cfg
            if len(bound) > 1 and spk:
                return spk, {}
    if match.get("asset_id"):
        return spk, by_id[match["asset_id"]]
    return spk, {}


def _tts_params_from_voice(voice_cfg: dict) -> dict:
    if not voice_cfg:
        return {}
    tts_voice = str(voice_cfg.get("tts_voice") or "").strip()
    tts_mood = str(voice_cfg.get("tts_mood") or "").strip()
    tts_rate = float(voice_cfg.get("tts_rate") or 1.0)
    has_rate = abs(tts_rate - 1.0) > 1e-3
    params: dict = {}
    instruct_parts = [p for p in (tts_voice, tts_mood) if p]
    if instruct_parts:
        params["instruct"] = "，".join(instruct_parts)
    if instruct_parts or has_rate:
        params["speed"] = round(max(0.5, min(2.0, tts_rate)), 2)
    return params


def _extract_shot_dialogue(shot, by_id: dict[int, dict], by_name: dict[str, dict]) -> tuple[str, str] | None:
    """从分镜摘要里尝试识别「角色：台词」或带引号台词（需能定位对话文本）。"""
    speakers = [by_id[aid]["asset_name"] for aid in shot_asset_ids(shot) if aid in by_id]
    return dialogue_line(str(shot["summary"] or ""), by_name, speakers)


def audio_submit(clip, user) -> dict:
    """把一条素材送进唯一队列。音频中心不另建队列，这里只建 Job。"""
    kind = clip["kind"]
    if kind == "sfx":
        raise AudioInvalid("环境音还没有可核对的自托管适配器，这一版标为实验态，不能提交")
    capability = "music" if kind == "music" else "tts"
    try:
        route = resolve_provider(capability)
    except NoRoute as exc:
        raise AudioInvalid(str(exc)) from exc
    if route["backend"] != "local":
        raise AudioInvalid("音频这一期只走本地轨；云端配音/音乐还没有接确认单")
    # 读路径：能力表是"打开一页"就要的东西，不代用户连服务。
    health = adapters.health(route["row"], probe_service=False)
    if health["state"] != "ok":
        raise AudioInvalid(f"{route['adapter'].label} 现在不可用：{health['detail']}")
    params: dict = {}
    if capability == "tts":
        names, profiles_by_id = _character_index(int(clip["project_id"]))
        speaker, voice_cfg = _resolve_character_voice(
            int(clip["project_id"]), str(clip["speaker"] or ""), clip["shot_id"],
            by_name=names, by_id=profiles_by_id)
        if speaker.lower() in names and not voice_cfg:
            raise AudioInvalid(f"「{speaker}」对应多个角色，请先核对本镜角色或填写唯一姓名")
        params.update(_tts_params_from_voice(voice_cfg))
    # 时长与字级时间戳由适配器自己写；这里只冻结文本与关联
    payload = SimpleNamespace(
        project_id=clip["project_id"], episode_id=clip["episode_id"],
        shot_id=clip["shot_id"], capability=capability,
        execution_mode="local", provider_code=route["provider"],
        model_code=route["model"], prompt=clip["text"], params=params,
        input_refs=[{"clip_id": clip["id"], "kind": kind,
                     "shot_id": clip["shot_id"]}],
        estimate=None, user_confirmed_cloud=False, priority=0,
        idempotency_key=None)
    try:
        prepared = prepare_job(payload, user["id"])
        with transaction():
            if not clips.same_draft(clip):
                raise AudioInvalid("音频素材已变化，请刷新后核对")
            job = submit_job(payload, user["id"], prepared=prepared)
            return audio_clip_view(clips.set_job(clip["id"], job["id"]))
    except JobInvalid as exc:
        raise AudioInvalid(str(exc)) from exc


def audio_batch_tts(project_id: int, episode_id: int, user: dict, *,
                    overwrite_existing: bool = False,
                    auto_submit: bool = False) -> dict:
    """按集批量生成/提交角色配音，并自动注入角色档案的专属音色、语速与情绪。"""
    ep = episodes.get(episode_id)
    if ep is None or int(ep["project_id"]) != int(project_id):
        raise AudioInvalid("创作单元不存在或不属于该项目")

    by_name, by_id = _character_index(project_id)
    existing = [audio_sync(c) for c in clips.list(project_id, None, episode_id)
                if c["kind"] in ("dialogue", "narration")]
    shots_with_audio = {int(c["shot_id"]) for c in existing if c["shot_id"] is not None}

    created_clip_ids: list[int] = []
    submitted_job_ids: list[int] = []
    skipped_shot_ids: list[int] = []
    voice_bindings: dict[str, dict] = {}
    warnings: list[str] = []

    # 1) 对尚未建音频条但摘要里包含明确台词的分镜，先自动建好 dialogue 草稿
    for shot in shots.list_by_episode(episode_id):
        sid = int(shot["id"])
        if sid in shots_with_audio:
            continue
        parsed = _extract_shot_dialogue(shot, by_id, by_name)
        if parsed is None:
            continue
        speaker, text = parsed
        row = clips.create(
            project_id=project_id, episode_id=episode_id, shot_id=sid,
            kind="dialogue", speaker=speaker, text=text, created_by=user["id"])
        created_clip_ids.append(int(row["id"]))
        existing.append(row)
        shots_with_audio.add(sid)

    # 2) 为本集待处理对白/旁白条目匹配角色音色，并在开启 auto_submit 时批量派发队列
    for clip in existing:
        cid = int(clip["id"])
        sid = clip["shot_id"]
        status = clip["status"]
        target_clip = clip
        if status in ("queued", "ready"):
            if not overwrite_existing or status == "queued":
                if sid is not None and int(sid) not in skipped_shot_ids:
                    skipped_shot_ids.append(int(sid))
                continue
            # overwrite_existing 且已就绪：复制一条新草稿再重生成，保留审计历史
            target_clip = clips.create(
                project_id=project_id, episode_id=episode_id, shot_id=sid,
                kind=clip["kind"], speaker=clip["speaker"], text=clip["text"],
                created_by=user["id"])
            cid = int(target_clip["id"])
            created_clip_ids.append(cid)

        matched_speaker, voice_cfg = _resolve_character_voice(
            project_id, str(target_clip["speaker"] or ""), sid,
            by_name=by_name, by_id=by_id)
        if matched_speaker.lower() in by_name and not voice_cfg:
            warnings.append(f"clip#{cid}：「{matched_speaker}」对应多个角色，请核对本镜角色或填写唯一姓名")
            continue
        tts_params = _tts_params_from_voice(voice_cfg)
        bind_key = matched_speaker or f"clip:{cid}"
        if voice_cfg:
            voice_bindings[bind_key] = {
                "asset_id": voice_cfg["asset_id"],
                "tts_voice": voice_cfg["tts_voice"],
                "tts_rate": voice_cfg["tts_rate"],
                "tts_mood": voice_cfg["tts_mood"],
                "params": tts_params,
            }
        note_text = str(target_clip["notes"] or "").strip()
        if not note_text and tts_params:
            note_text = f"音色绑定：{tts_params.get('instruct', '默认')}（语速 {tts_params.get('speed', 1.0)}x）"
        if matched_speaker != str(target_clip["speaker"] or "") or note_text != str(target_clip["notes"] or ""):
            target_clip = clips.update(
                cid, kind=target_clip["kind"], speaker=matched_speaker,
                text=target_clip["text"], notes=note_text, expected=target_clip) or target_clip

        if auto_submit:
            try:
                submitted = audio_submit(target_clip, user)
                if submitted.get("job_id") is not None:
                    submitted_job_ids.append(int(submitted["job_id"]))
            except AudioInvalid as exc:
                warnings.append(f"clip#{cid}: {exc}")

    return {
        "project_id": project_id,
        "episode_id": episode_id,
        "created_clip_ids": created_clip_ids,
        "submitted_job_ids": submitted_job_ids,
        "skipped_shot_ids": skipped_shot_ids,
        "voice_bindings": voice_bindings,
        "warnings": warnings,
    }


def audio_lip_sync(
    clip,
    user: dict,
    *,
    shot_id: int | None = None,
    execution_mode: str | None = None,
    provider_code: str | None = None,
    model_code: str | None = None,
    prompt: str = "",
) -> dict:
    """把已就绪配音提交为视频对口型任务，统一进入 Job 队列。"""
    clip = audio_sync(clip)
    if clip["status"] != "ready" or not str(clip["path"] or "").strip():
        raise AudioInvalid("台词音频尚未生成就绪，请先完成配音后再发起对口型")

    if clip["kind"] not in ("dialogue", "narration") or not clip["mix_enabled"]:
        raise AudioInvalid("请先选用参与混音的台词或旁白")
    if shot_id and clip["shot_id"] and int(shot_id) != clip["shot_id"]:
        raise AudioInvalid("音频已关联其他分镜，请核对目标镜头")
    target_shot_id = shot_id if shot_id is not None else clip["shot_id"]
    if target_shot_id is None:
        raise AudioInvalid("请先为该音频绑定所属分镜，或在请求中指定 shot_id")
    shot = shots.get(int(target_shot_id))
    if shot is None:
        raise AudioInvalid("指定的分镜不存在")
    ep = episodes.get(int(shot["episode_id"]))
    if ep is None or int(ep["project_id"]) != int(clip["project_id"]):
        raise AudioInvalid("指定分镜不属于该音频所在项目")

    if clip["episode_id"] and clip["episode_id"] != ep["id"]:
        raise AudioInvalid("指定分镜不属于该音频所在集")
    audio_path = str(clip["path"]).strip()
    use_provider = (provider_code or "").strip()
    use_model = (model_code or "").strip()
    use_mode = execution_mode

    src_kind, src_path = shot_input(int(clip["project_id"]), shot)
    if use_provider == "mock":
        use_mode = "local"
        use_model = use_model or "mock-1"
        src_kind = src_kind or "mock"
        params: dict = {
            "media": "mp4",
            "sleep": 0.05,
        }
    elif use_provider and use_provider != "ffmpeg":
        if not src_path:
            raise AudioInvalid("该分镜尚未生成可用视频或首帧图，无法对口型")
        params = {
            "operation": "lip_sync",
            "clip_id": int(clip["id"]),
            "shot_id": int(target_shot_id),
            "audio_path": audio_path,
            "source_video": src_path if src_kind == "video" else "",
            "source_image": src_path if src_kind == "image" else "",
        }
    else:
        if not src_path:
            raise AudioInvalid("该分镜尚未生成可用视频或首帧图，无法对口型")
        use_mode = "local"
        use_provider = "ffmpeg"
        use_model = "ffmpeg-lipsync-1"
        params = {
            "operation": "lip_sync",
            "clip_id": int(clip["id"]),
            "shot_id": int(target_shot_id),
            "audio_path": audio_path,
            "source_video": src_path if src_kind == "video" else "",
            "source_image": src_path if src_kind == "image" else "",
        }

    text_hint = (prompt or str(clip["text"] or "")).strip()[:160]
    payload = SimpleNamespace(
        project_id=int(clip["project_id"]),
        episode_id=int(shot["episode_id"]),
        shot_id=int(target_shot_id),
        capability="video",
        execution_mode=use_mode,
        provider_code=use_provider,
        model_code=use_model,
        prompt=f"对口型（{clip['speaker'] or '配音'}）：{text_hint}",
        params=params,
        input_refs=[
            {"clip_id": int(clip["id"]), "shot_id": int(target_shot_id), "operation": "lip_sync"},
        ],
        estimate=None,
        user_confirmed_cloud=False,
        priority=0,
        idempotency_key=None,
    )
    try:
        job = submit_job(payload, user["id"])
    except JobInvalid as exc:
        raise AudioInvalid(str(exc)) from exc
    return {
        "clip_id": int(clip["id"]),
        "shot_id": int(target_shot_id),
        "job_id": int(job["id"]),
        "job_status": str(job["status"]),
        "provider_code": str(job["provider_code"]),
        "model_code": str(job["model_code"]),
        "source_kind": src_kind or "mock",
        "audio_path": audio_path,
    }


MAX_AUDIO_BYTES = 50 * 1024 * 1024


AUDIO_MIME_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
                    "flac": "audio/flac", "m4a": "audio/mp4"}


def _sniff_audio_ext(header: bytes) -> str | None:
    """按文件头魔数识别常见外部音频格式，拒绝文本/图片等伪装文件。"""
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "wav"
    if len(header) >= 3 and header[:3] == b"ID3":
        return "mp3"
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        return "mp3"
    if len(header) >= 4 and header[:4] == b"OggS":
        return "ogg"
    if len(header) >= 4 and header[:4] == b"fLaC":
        return "flac"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "m4a"
    return None


def audio_upload(clip, stream: BinaryIO, filename: str | None = None,
                 content_type: str | None = None) -> dict:
    """上传外部音频文件（如 Google Lyria BGM 或外部配音）并标记素材就绪。"""
    _ = (filename, content_type)
    if clip["status"] not in ("draft", "failed"):
        raise AudioInvalid("这条素材已经在队列里或已就绪；要替换请先删除或新建一条")
    project_id = int(clip["project_id"])
    folder = FILES_DIR / "audio" / str(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / f"{uuid.uuid4().hex}.tmp"
    target = None
    committed = False
    try:
        limit = f"音频文件大小超过上限 {MAX_AUDIO_BYTES // 1024 // 1024}MB"
        with temp.open("x+b") as out:
            copy = MediaCopy(stream, out, MAX_AUDIO_BYTES, limit)
            try:
                while copy.read():
                    pass
            except HTTPException as exc:
                if exc.status_code != 413:
                    raise
                raise AudioInvalid(limit) from exc  # 音频上传沿用 422
            if not copy.size:
                raise AudioInvalid("上传的音频文件为空")
            out.seek(0)
            ext = _sniff_audio_ext(out.read(32))
            if ext is None:
                raise AudioInvalid("仅支持 MP3 / WAV / OGG / FLAC / M4A 音频文件，请检查文件内容")
        target = temp.with_suffix("." + ext)
        rel_path = f"audio/{project_id}/{target.name}"
        os.replace(temp, target)
        with transaction():
            if not clips.same_draft(clip):
                raise HTTPException(409, "音频素材已变化，请刷新后核对")
            clips.finish(int(clip["id"]), status="ready", path=rel_path, duration_ms=None,
                         external=True, timestamps=[], visemes=[])
            updated = clips.get(int(clip["id"]))
            if updated is None:
                raise AudioInvalid("音频素材不存在")
        committed = True
    finally:
        temp.unlink(missing_ok=True)
        if not committed and target is not None:
            target.unlink(missing_ok=True)
    if clip["status"] == "failed" and clip["path"] != rel_path:
        try:
            cleanup_uploaded_audio(clip)
        except (OSError, RuntimeError, ValueError):
            _LOG.warning("清理素材 %s 的旧音频文件失败", clip["id"], exc_info=True)
    return audio_clip_view(updated)


def cleanup_uploaded_audio(clip) -> None:
    """删除由外部上传写入 FILES_DIR/audio/ 的音频文件，不动作业产物目录。"""
    target = resolve_uploaded_audio(clip["project_id"], str(clip["path"] or ""))
    if target is not None:
        target.unlink(missing_ok=True)
