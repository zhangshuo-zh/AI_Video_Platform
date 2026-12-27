"""直切成片局部合成。只读同集历史成片，临时分段只在本次作业目录内存活。"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from itertools import accumulate
from pathlib import Path

import jobfiles
from config import COMPOSE_INCREMENTAL
from repositories.compositions import compositions

from composition import aac, interpolate, validators
from composition.encoding import audio_args, concat_line, snapshot_digest, video_codec, video_filters
from composition.packets import Execute, PacketIndex, UnsafeCut, probe


def frame_counts(shots: list[dict], fps: int) -> list[int]:
    # 各镜单独还原帧数。逐镜毫秒舍入误差不应累加到片尾，最后仍需对照原版真实包。
    return [round(s["duration_ms"] * fps / 1000) for s in shots]


def profile(timeline, params, width, height, fps, interp, ducking) -> dict | None:
    shots = timeline["shots"]
    if (interp or timeline.get("mode") != "standard" or timeline.get("subtitles")
            or (width, height, fps, ducking) != (params.get("width"), params.get("height"),
                                               params.get("fps"), params.get("bgm_ducking", True))
            or any(s.get("transition", "cut") != "cut" or s["video"].get("media_kind") != "video"
                   or not s["video"].get("sha256") for s in shots)
            or min(frame_counts(shots, fps)) < 3):
        return None
    return {"schema": 1, "width": width, "height": height, "fps": fps, "codec": video_codec(float(fps))}


def force_keys(shots: list[dict], fps: int) -> list[str]:
    # 封闭 GOP，避免旧片的 B 帧跨越切点。插帧和跨镜滤镜仍按原有全片流程。
    starts = list(accumulate(frame_counts(shots, fps)))[:-1]
    return ["-forced-idr", "1", "-force_key_frames", ",".join(f"{n/fps:.9f}" for n in starts)] if starts else []


def changed_indices(old: dict, current: dict) -> list[int]:
    before, after = old["shots"], current["shots"]
    if [s["shot_id"] for s in before] != [s["shot_id"] for s in after]:
        raise UnsafeCut("镜头增删或顺序变化")
    changed = []
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        if a["duration_ms"] != b["duration_ms"]:
            raise UnsafeCut("剪入时长变化")
        if (any(a["video"].get(k) != b["video"].get(k) for k in ("sha256", "job_id", "artifact_index"))
                or any(a.get(k, 0) != b.get(k, 0) for k in ("trim_in_ms", "trim_out_ms"))):
            changed.append(i)
    if len(changed) == len(after):
        raise UnsafeCut("全部镜头均已变化")
    return changed


def _candidate(row, timeline: dict, params: dict, recipe: dict):
    preferred = (timeline.get("rework") or {}).get("source_id") or (params.get("cut_copy") or {}).get("base_id")
    base = compositions.previous_render(row["project_id"], row["episode_id"], row["version"], preferred)
    if not base:
        raise UnsafeCut("没有可复用的原版")
    receipt = json.loads(base["resources_json"] or "{}")
    old = json.loads(base["timeline_json"])
    settings = json.loads(base["params_json"])
    if (not isinstance(receipt, dict) or receipt.get("render_profile") != recipe or receipt.get("composition_id") != base["id"]
            or receipt.get("params_sha") != snapshot_digest(settings)
            or receipt.get("timeline_sha") != snapshot_digest(old)):
        raise UnsafeCut("原版参数、时间线或编码凭据不匹配")
    changed = changed_indices(old, timeline)
    copy_audio = (old.get("audio") == timeline.get("audio") and old.get("foley") == timeline.get("foley")
                  and all(settings.get(k) == params.get(k) for k in ("bgm_ducking", "audio_gains_db")))
    return base, receipt, changed, copy_audio


def _scope(base, timeline, changed, copy_audio):
    indexes = set(changed)
    shots = timeline["shots"]
    return {"mode": "incremental", "base_id": base["id"], "base_version": base["version"],
            "encoded": [shots[i]["seq"] for i in changed],
            "reused": [s["seq"] for i, s in enumerate(shots) if i not in indexes],
            "audio": ("copy" if copy_audio else "mix") if timeline.get("audio") else "none"}


def forecast(timeline: dict, params: dict) -> dict:
    """只核对快照和历史凭据。输出字节、补帧条件及切点仍以执行期校验为准。"""
    try:
        if params.get("force_full"):
            raise UnsafeCut("已指定整片重算")
        if not COMPOSE_INCREMENTAL:
            raise UnsafeCut("已关闭增量合成")
        if timeline.get("mode") != "standard":
            raise UnsafeCut("动态预演需要整片处理")
        if timeline.get("subtitles"):
            raise UnsafeCut("字幕烧录需要整片处理")
        if any(s.get("transition", "cut") != "cut" for s in timeline["shots"]):
            raise UnsafeCut("叠化或淡黑转场需要整片处理")
        recipe = profile(timeline, params, params["width"], params["height"], params["fps"],
                         None, params.get("bgm_ducking", True))
        if not recipe:
            raise UnsafeCut("时间线不符合分段条件")
        eid = timeline["episode"]["id"]
        row = {"project_id": timeline["project_id"], "episode_id": eid, "version": compositions.next_version(eid)}
        base, _, changed, copy_audio = _candidate(row, timeline, params, recipe)
        return _scope(base, timeline, changed, copy_audio)
    except UnsafeCut as exc:
        reason = str(exc)
    except (TypeError, ValueError, IndexError, KeyError):
        reason = "历史合成记录不完整"
    return {"mode": "full", "reason": reason}


def _source(row: sqlite3.Row, timeline: dict, params: dict, recipe: dict):
    base, receipt, changed, copy_audio = _candidate(row, timeline, params, recipe)
    path = jobfiles.resolve_artifact(base["output_path"])
    directory = (jobfiles.JOBS_DIR.resolve() / str(base["job_id"]) / "outputs")
    if (path is None or path != directory / f"{base['job_id']}-compose.mp4"
            or json.loads(base["result_paths_json"]) != [base["output_path"]]
            or receipt.get("artifact_sha256") != [base["sha256"]]
            or validators.media_digest(path) != base["sha256"]):
        raise UnsafeCut("原版成片缺失或摘要不符")
    return base, path, changed, copy_audio


def _video_parts(ffmpeg: str, temp: Path, source: Path, index: PacketIndex, shots: list[dict],
                 frames: list[int], changed: list[int], recipe: dict, execute: Execute) -> Path:
    fps = recipe["fps"]
    parts = [temp / f"old-{i}.mp4" for i in range(len(shots))]
    boundaries = ",".join(map(str, list(accumulate(frames))[:-1]))
    # 为每个输出分别编码。限定同时打开的解码器与编码器数量，长集不会一次打开数百个。
    for start in range(0, len(changed), 4):
        batch = changed[start:start + 4]
        argv = [ffmpeg, "-v", "error", "-nostdin", "-y"]
        if start == 0:
            argv += ["-i", str(source)]
        for i in batch:
            target = validators.resolve_timeline_media(shots[i]["video"])
            if target is None:
                raise UnsafeCut("替换素材已不可用")
            argv += ["-i", str(target)]
        if start == 0:
            argv += ["-map", "0:v:0", "-c:v", "copy", "-f", "segment", "-segment_frames", boundaries,
                     "-reset_timestamps", "1", str(temp / "old-%d.mp4")]
        for j, i in enumerate(batch, int(start == 0)):
            parts[i] = temp / f"new-{i}.mp4"
            filters = video_filters(shots[i], recipe["width"], recipe["height"], float(fps))
            argv += ["-map", f"{j}:v:0", "-vf", filters, *video_codec(float(fps)), str(parts[i])]
        execute(argv, "切分原版并编码变化镜头" if not start else "编码下一组变化镜头")
    for i in changed:
        part = probe(parts[i], [frames[i]], fps, temp, execute)
        if part.codec != index.codec:
            raise UnsafeCut("替换镜头编码头不兼容")
        index.video[i] = part.video[0]
    listing = temp / "shots.txt"
    # 显式指定每段帧长，避免首段 B 帧引起的容器起点偏移进入下一段。
    listing.write_text("".join(f"{concat_line(p)}\nduration {n/fps:.9f}\n"
                               for p, n in zip(parts, frames, strict=True)), encoding="utf-8")
    return listing


def _render(spec, row, temp: Path, execute: Execute) -> dict:
    meta = spec.meta
    recipe = meta["render_profile"]
    timeline = json.loads(row["timeline_json"])
    params = json.loads(row["params_json"])
    if snapshot_digest(timeline) != meta["timeline_sha"] or snapshot_digest(params) != meta["params_sha"]:
        raise UnsafeCut("合成快照已变更")
    base, source, changed, copy_audio = _source(row, timeline, params, recipe)
    shots = timeline["shots"]
    fps = recipe["fps"]
    frames = frame_counts(shots, fps)
    expected = probe(source, frames, fps, temp, execute)
    ffmpeg = spec.argv[0]
    argv = [ffmpeg, "-v", "error", "-nostdin", "-y"]
    if changed:
        listing = _video_parts(ffmpeg, temp, source, expected, shots, frames, changed, recipe, execute)
        argv += ["-f", "concat", "-safe", "0", "-auto_convert", "0", "-i", str(listing)]
    else:
        argv += ["-i", str(source)]
    if copy_audio and timeline.get("audio"):
        if changed:
            argv += ["-i", str(source)]
        audio = ["-map", "1:a:0" if changed else "0:a:0", "-c:a", "copy"]
        if expected.short_aac_tail:
            audio += aac.copy_filters([0], ffmpeg, lambda cmd: execute(cmd, "检查原音轨封装能力"))
    else:
        inputs, audio, _ = audio_args(
            timeline, video_inputs_count=1, bgm_ducking=params.get("bgm_ducking", True),
            independent_levels="audio_gains_db" in params or bool(timeline.get("foley")),
            total_ms=timeline["total_duration_ms"])
        argv += inputs
    output = temp / "joined.mp4"
    execute([*argv, "-map", "0:v:0", "-c:v", "copy", *audio, "-movflags", "+faststart", str(output)],
            "合并局部画面与整集声音")
    result = probe(output, frames, fps, temp, execute)
    if result.video != expected.video or result.codec != expected.codec or (
            copy_audio and result.audio != expected.audio):
        raise UnsafeCut("拼接后编码包或时间戳发生变化")
    if validators.media_digest(source) != base["sha256"]:
        raise UnsafeCut("合成期间原版已变化")
    os.replace(output, spec.expected[0])
    return _scope(base, timeline, changed, copy_audio)


def try_render(job, spec, execute: Execute) -> bool:
    """只有本地复用失败才降级。取消、超时、租约丢失和数据库故障继续交给 Worker。"""
    meta = spec.meta
    if not meta.get("composition_id"):
        return False
    try:
        if meta.get("force_full"):
            raise UnsafeCut("已指定整片重算")
        if not COMPOSE_INCREMENTAL:
            raise UnsafeCut("已关闭增量合成")
        if not meta.get("render_profile"):
            raise UnsafeCut("当前时间线需要整片处理")
        row = compositions.get(meta["composition_id"])
        if not row or row["job_id"] != job["id"] or row["project_id"] != job["project_id"]:
            raise UnsafeCut("作业归属不匹配")
        with tempfile.TemporaryDirectory(dir=spec.cwd, prefix="partial-") as work:
            meta["render"] = _render(spec, row, Path(work), execute)
        return True
    except UnsafeCut as exc:
        reason = str(exc)
    except (OSError, TypeError, KeyError, ValueError, ZeroDivisionError, validators.MediaInvalid,
            interpolate.InterpolateUnavailable):
        reason = "原版或分段校验未通过"
    meta["render"] = {"mode": "full", "reason": reason}
    return False
