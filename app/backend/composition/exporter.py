"""一键导出剪映草稿包（draft_content.json）与 Final Cut Pro X XML（timeline.fcpxml）ZIP 工程包。"""
from __future__ import annotations

import errno
import hashlib
import json
import shutil
import uuid
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import jobfiles
from composition import service as composition_service
from composition.timing import placements
from composition.validators import MediaInvalid, resolve_timeline_audio, resolve_timeline_media, verify_inputs
from repositories.compositions import compositions


def _fcpxml_time(ms: int, fps: int = 24) -> str:
    frames = max(0, int(round((ms / 1000.0) * fps)))
    return f"{frames}/{fps}s"


def _build_fcpxml(ep_tag: str, shots: list[dict], audio: list[dict],
                  fps: int, width: int, height: int) -> str:
    resources = [
        f'<format id="r1" name="FFVideoFormat{height}p{fps}" frameDuration="1/{fps}s" '
        f'width="{width}" height="{height}"/>'
    ]
    spine_items: list[str] = []
    audio_clips_xml: list[str] = []
    spans = placements(shots)
    for idx, (s, span) in enumerate(zip(shots, spans, strict=True)):
        res_id = f"r_v{idx + 1}"
        seq = int(s.get("seq") or idx + 1)
        rel_name = xml_escape(s.get("_export_rel") or f"media/{ep_tag}_Shot{seq:03d}.mp4")
        dur_ms = span.duration_ms
        raw_ms = int(s.get("raw_duration_ms") or (dur_ms + int(s.get("trim_in_ms") or 0)))
        trim_in_ms = max(0, int(s.get("trim_in_ms") or 0))
        title = xml_escape(f"{ep_tag}_Shot{seq:03d}")
        resources.append(
            f'<asset id="{res_id}" name="{title}" src="./{rel_name}" '
            f'start="0s" duration="{_fcpxml_time(raw_ms, fps)}" hasVideo="1" format="r1"/>'
        )
        spine_items.append(
            f'<asset-clip name="{title}" ref="{res_id}" '
            f'offset="{_fcpxml_time(span.start_ms, fps)}" '
            f'start="{_fcpxml_time(trim_in_ms, fps)}" '
            f'duration="{_fcpxml_time(dur_ms, fps)}"/>'
        )

    for idx, a in enumerate(audio):
        res_id = f"r_a{idx + 1}"
        cid = int(a.get("clip_id") or idx + 1)
        rel_name = xml_escape(a.get("_export_rel") or f"audio/{ep_tag}_Audio{cid:03d}.wav")
        a_dur_ms = max(1, int(a.get("duration_ms") or 2000))
        trim_ms = int(a.get("trim_in_ms") or 0)
        raw_ms = a.get("_source_ms") or a_dur_ms
        a_start_ms = max(0, int(a.get("start_ms") or 0))
        title = xml_escape(f"{ep_tag}_Audio{cid:03d}_{a.get('kind') or 'audio'}")
        resources.append(
            f'<asset id="{res_id}" name="{title}" src="./{rel_name}" '
            f'start="0s" duration="{_fcpxml_time(raw_ms, fps)}" hasAudio="1"/>'
        )
        audio_clips_xml.append(
            f'<asset-clip name="{title}" ref="{res_id}" lane="{-(idx + 1)}" '
            f'offset="{_fcpxml_time(a_start_ms, fps)}" start="{_fcpxml_time(trim_ms, fps)}" '
            f'duration="{_fcpxml_time(a_dur_ms, fps)}">'
            f'<adjust-volume amount="{float(a.get("gain_db", 0)):.2f}dB"/></asset-clip>'
        )

    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE fcpxml>',
        '<fcpxml version="1.10">',
        '  <resources>',
        *[f'    {item}' for item in resources],
        '  </resources>',
        f'  <library><event name="{xml_escape(ep_tag)}"><project name="{xml_escape(ep_tag)}">',
        f'    <sequence format="r1" duration="{_fcpxml_time(spans[-1].end_ms if spans else 100, fps)}">',
        '      <spine>',
        *[f'        {item}' for item in spine_items],
        *[f'        {item}' for item in audio_clips_xml],
        '      </spine>',
        '    </sequence>',
        '  </project></event></library>',
        '</fcpxml>',
    ])


def _build_jianying_draft(ep_tag: str, shots: list[dict], audio: list[dict],
                          srt_rel: str, width: int, height: int) -> dict:
    """生成兼容剪映草稿格式的 `draft_content.json`（微秒时间轴 + 标准片段结构）。"""
    materials_videos: list[dict] = []
    materials_audios: list[dict] = []
    video_segments: list[dict] = []
    audio_segments: list[dict] = []

    spans = placements(shots)
    for idx, (s, span) in enumerate(zip(shots, spans, strict=True)):
        seq = int(s.get("seq") or idx + 1)
        rel_name = s.get("_export_rel") or f"media/{ep_tag}_Shot{seq:03d}.mp4"
        dur_ms = span.duration_ms
        raw_ms = int(s.get("raw_duration_ms") or (dur_ms + int(s.get("trim_in_ms") or 0)))
        dur_us = dur_ms * 1000
        trim_in_us = max(0, int(s.get("trim_in_ms") or 0)) * 1000
        mat_id = str(uuid.uuid4())
        materials_videos.append({
            "id": mat_id,
            "path": f"./{rel_name}",
            "material_name": f"{ep_tag}_Shot{seq:03d}",
            "type": "photo" if (s.get("video") or {}).get("media_kind") == "image" else "video",
            "duration": raw_ms * 1000,
            "width": int((s.get("video") or {}).get("width") or width),
            "height": int((s.get("video") or {}).get("height") or height),
        })
        video_segments.append({
            "id": str(uuid.uuid4()),
            "material_id": mat_id,
            "source_timerange": {"start": trim_in_us, "duration": dur_us},
            "target_timerange": {"start": span.start_ms * 1000, "duration": dur_us},
            "track_index": 0, "volume": 0.0,
            "transition": str(s.get("transition") or "cut"),
        })

    for idx, a in enumerate(audio):
        cid = int(a.get("clip_id") or idx + 1)
        rel_name = a.get("_export_rel") or f"audio/{ep_tag}_Audio{cid:03d}.wav"
        a_dur_us = max(1, int(a.get("duration_ms") or 2000)) * 1000
        a_start_us = max(0, int(a.get("start_ms") or 0)) * 1000
        mat_id = str(uuid.uuid4())
        materials_audios.append({
            "id": mat_id,
            "path": f"./{rel_name}",
            "name": f"{ep_tag}_Audio{cid:03d}_{a.get('kind') or 'audio'}",
            "type": "extract_music" if a.get("kind") == "music" else "sound",
            "duration": a.get("_source_ms", 0) * 1000 or a_dur_us,
        })
        audio_segments.append({
            "id": str(uuid.uuid4()),
            "material_id": mat_id,
            "volume": 10 ** (float(a.get("gain_db", 0)) / 20),
            "source_timerange": {"start": int(a.get("trim_in_ms") or 0) * 1000, "duration": a_dur_us},
            "target_timerange": {"start": a_start_us, "duration": a_dur_us},
        })

    return {
        "id": str(uuid.uuid4()),
        "name": ep_tag,
        "version": 360000,
        "duration": spans[-1].end_ms * 1000 if spans else 0,
        "canvas_config": {"width": width, "height": height, "ratio": f"{width}:{height}"},
        "materials": {
            "videos": materials_videos,
            "audios": materials_audios,
            "subtitles": [{"path": f"./{srt_rel}"}] if srt_rel else [],
        },
        "tracks": [
            {"id": str(uuid.uuid4()), "type": "video", "segments": video_segments},
            {"id": str(uuid.uuid4()), "type": "audio", "segments": audio_segments},
        ],
    }


def write_media(zf: zipfile.ZipFile, src: Path, name: str, expected_digest: str | None = None) -> None:
    """对写进 ZIP 的字节复核摘要，避免预检后到打包前换件。"""
    stored = src.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".aac", ".mp3", ".m4a", ".flac", ".ogg"}
    member = zipfile.ZipInfo.from_file(src, arcname=name)
    member.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    checksum = hashlib.sha256() if expected_digest is not None else None
    with src.open("rb") as origin, zf.open(member, "w") as target:
        for chunk in iter(lambda: origin.read(1024 * 1024), b""):
            if checksum:
                checksum.update(chunk)
            target.write(chunk)
    if checksum and checksum.hexdigest() != expected_digest:
        raise composition_service.CompositionInvalid(f"工程包文件 {name} 内容已变更，请核对后重新合成")


def build_export_bundle_zip(composition_id: int, destination: Path) -> str:
    """把成片时间线关联的媒体、字幕、剪映草稿 JSON 与 FCPXML 打包为临时 ZIP，返回下载名。"""
    row = compositions.get(composition_id)
    if row is None:
        raise composition_service.CompositionMissing("成片记录不存在")
    project_id = int(row["project_id"])
    episode_id = int(row["episode_id"])
    ep_seq = int(row["episode_seq"] or 1)
    ep_tag = f"S01E{ep_seq:02d}"

    try:
        timeline = json.loads(row["timeline_json"] or "{}")
        params = json.loads(row["params_json"] or "{}")
    except ValueError as exc:
        raise composition_service.CompositionInvalid("成片时间线格式损坏") from exc

    foley = timeline.get("foley")
    approved_media = None
    # 普通工程包仅含剪辑草稿与输入文件。拟音包另含成片，必须通过整条审核。
    if foley:
        from repositories.jobs import jobs
        from services.artifact_state import load_artifact_states
        from services.media_selection import matches_output

        job = jobs.get(row["job_id"]) if row["job_id"] else None
        if job is None or job["project_id"] != project_id or job["episode_id"] != episode_id:
            raise composition_service.CompositionInvalid("没有与该成片对应的作业")
        state = load_artifact_states([job], project_id=project_id, verify=True)[job["id"]]
        approved_media = jobfiles.resolve_artifact(row["output_path"] or "")
        if row["output_path"] and (not approved_media or not row["sha256"] or not matches_output(state, row)):
            raise composition_service.CompositionInvalid("已审核的成片文件缺失或已变更")
        if not approved_media or not state.whole_approved:
            raise composition_service.CompositionInvalid("请先在审核中心通过整条成片产物，再导出")

    width = int(row["width"] or params.get("width") or 1280)
    height = int(row["height"] or params.get("height") or 720)
    fps = int(params.get("fps") or 24)
    shots = [dict(s) for s in (timeline.get("shots") or [])]
    audio = [dict(a) for a in (timeline.get("audio") or [])]

    missing: list[str] = []
    shot_sources: list[tuple[dict, Path, str]] = []
    for idx, shot in enumerate(shots):
        seq = int(shot.get("seq") or idx + 1)
        vinfo = shot.get("video") or {}
        src = resolve_timeline_media(vinfo)
        suffix = src.suffix if src is not None and src.suffix else ".mp4"
        export_rel = f"media/{ep_tag}_Shot{seq:03d}{suffix}"
        shot["_export_rel"] = export_rel
        if src is None or not src.is_file():
            ver = vinfo.get("job_id") or vinfo.get("path") or "未知版本"
            missing.append(f"第 {seq} 镜视频素材缺失（{ver}）")
        else:
            shot_sources.append((shot, src, export_rel))

    audio_sources: list[tuple[dict, Path, str]] = []
    for idx, clip in enumerate(audio):
        cid = int(clip.get("clip_id") or idx + 1)
        if clip.get("kind") == "original":
            # 工程的原声轨复用对应视频文件，避免重复打包和重复播放。
            source_shot = next((s for s in shots if s["shot_id"] == clip.get("shot_id")), None)
            if not source_shot:
                raise composition_service.CompositionInvalid("原声没有对应镜头")
            clip["_export_rel"] = source_shot["_export_rel"]
            clip["_source_ms"] = source_shot["raw_duration_ms"]
            continue
        src = resolve_timeline_audio(project_id, clip)
        suffix = src.suffix if src is not None and src.suffix else ".wav"
        kind = str(clip.get("kind") or "audio")
        export_rel = f"audio/{ep_tag}_Audio{cid:03d}_{kind}{suffix}"
        clip["_export_rel"] = export_rel
        if src is None or not src.is_file():
            ref = clip.get("path") or f"Audio#{cid}"
            missing.append(f"音轨 #{cid}（{kind}）素材缺失（{ref}）")
        else:
            audio_sources.append((clip, src, export_rel))

    if missing:
        raise composition_service.CompositionInvalid(
            "导出工程包失败，以下媒体文件缺失：" + "；".join(missing)
        )

    if timeline.get("project_id") != project_id or timeline.get("episode", {}).get("id") != episode_id:
        raise composition_service.CompositionInvalid("时间线归属与成片不符，请重新发起合成")
    try:
        verify_inputs(timeline, probe=False)
    except MediaInvalid as exc:
        raise composition_service.CompositionInvalid(exc.message) from exc

    extra_sources: dict[str, tuple[Path, str]] = {}
    if foley and approved_media:
        from composition.foley_store import revision_dir
        from composition.foley_recipe import groups_for

        folder = revision_dir(project_id, foley["revision"])
        extra_sources[f"{ep_tag}.mp4"] = (approved_media, row["sha256"])
        try:
            groups_for(foley["recipe"])  # Frozen paths must be valid even after a rollback.
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            raise composition_service.CompositionInvalid("冻结的拟音清单损坏") from exc
        for name in foley["recipe"]["tracks"]:
            source = folder / f"source-{name}.wav"
            if not source.is_file():
                raise composition_service.CompositionInvalid(f"冻结的拟音源分轨 {name} 不在了")
            digest = foley.get("source_sha256", {}).get(name)
            if not digest:
                raise composition_service.CompositionInvalid(f"拟音源分轨 {name} 缺少校验信息，请重新合成")
            extra_sources[f"foley/{name}.wav"] = (source, digest)
    size = sum(src.stat().st_size for _, src, _ in shot_sources + audio_sources)
    size += sum(src.stat().st_size for src, _digest in extra_sources.values())
    if shutil.disk_usage(destination.parent).free < size + 16 * 1024**2:
        raise OSError(errno.ENOSPC, "工程包临时空间不足")

    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for shot, src, export_rel in shot_sources:
            write_media(zf, src, export_rel, shot["video"]["sha256"])

        for clip, src, export_rel in audio_sources:
            write_media(zf, src, export_rel, clip["sha256"])

        if foley and approved_media:
            for arcname, (source, digest) in extra_sources.items():
                write_media(zf, source, arcname, digest)
        if foley or timeline.get("source_audio"):
            mix_path = "foley/composition-mix.json" if foley else "composition-mix.json"
            zf.writestr(mix_path, json.dumps({
                "source_audio": timeline.get("source_audio", "off"),
                "bgm_ducking": params.get("bgm_ducking", True),
                "audio_gains_db": params.get("audio_gains_db", {}),
                "tracks": [{key: clip.get(key) for key in
                            ("_export_rel", "kind", "speaker", "start_ms", "duration_ms", "gain_db",
                             "trim_in_ms", "fade_in_ms", "fade_out_ms")}
                           for clip in audio],
            }, ensure_ascii=False, indent=2))
        if foley and approved_media:
            zf.writestr("foley/workflow.json", json.dumps(foley["recipe"], ensure_ascii=False, indent=2))
        srt_rel = f"subtitles/{ep_tag}.srt"
        sub_list = timeline.get("subtitles") or []
        sub_bytes: bytes | None = None
        if sub_list and isinstance(sub_list[0].get("text"), str):
            sub_bytes = sub_list[0]["text"].encode("utf-8")
            if sub_list[0].get("suffix") == ".vtt":
                srt_rel = f"subtitles/{ep_tag}.vtt"
        elif sub_list:
            raise composition_service.CompositionInvalid("时间线字幕快照损坏，请重新发起合成")
        else:
            sub_bytes = (timeline.get("draft_srt") or "").encode("utf-8")
        if sub_bytes:
            zf.writestr(srt_rel, sub_bytes)
        else:
            srt_rel = ""

        draft = _build_jianying_draft(ep_tag, shots, audio, srt_rel, width, height)
        fcpxml = _build_fcpxml(ep_tag, shots, audio, fps, width, height)
        zf.writestr("draft_content.json", json.dumps(draft, ensure_ascii=False, indent=2))
        zf.writestr(
            "draft_meta_info.json",
            json.dumps({"draft_name": ep_tag, "version": int(row["version"]),
                        "composition_id": composition_id}, ensure_ascii=False, indent=2),
        )
        zf.writestr("timeline.fcpxml", fcpxml)

    return f"{ep_tag}_v{row['version']}_bundle.zip"
