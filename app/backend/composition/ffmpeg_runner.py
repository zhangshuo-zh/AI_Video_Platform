"""把成片时间线翻译成一条 FFmpeg 命令，并在跑完后验真（阶段 D）。

为什么不在请求线程里直接调 FFmpeg：合成是 CPU 重活，可能跑几分钟；它必须
走 Job → worker 那条现成的路（不建第二个队列）。这里只负责构造 argv 与
读出结果，Job 状态仍由 worker 统一收尾。

安全边界：
  * argv 是数组，`shell=False`；镜头路径来自库里的 Job 相对路径，逐条过
    `jobfiles.resolve_artifact` 的边界，不接受调用方拼绝对路径；
  * concat 清单写在**本次 Job 的 outputs/** 里，不落共享目录；
  * 不因为 ffmpeg 返回 0 就记成功——`post_check()` 用 ffprobe 复核分辨率、
    编码、时长与音轨，缺一项就抛错。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from config import (FFMPEG_BIN, COMPOSE_CRF, COMPOSE_INTERPOLATE, COMPOSE_PRESET)
from jobfiles import resolve_artifact, resolve_subtitle
from runners import RunSpec, RunnerUnavailable

from composition import incremental, interpolate, packets, validators
from composition.aac import AAC_ENCODER
from composition.encoding import audio_args, concat_line, snapshot_digest, video_codec, video_filters
from composition.lip_sync import LipSyncInvalid, resolve_lip_sync_inputs
from composition.timing import placements
from composition.validators import MediaInvalid, resolve_timeline_media


class CompositionJobInvalid(Exception):
    """作业参数或成片记录不成立（不是环境问题，重试同样会失败）。"""


def _build_lip_sync(job, params: dict, outputs: Path, ffmpeg: str) -> RunSpec:
    """使用 FFmpeg 将已就绪配音音轨与分镜视频或关键帧合成对口型预览视频。"""
    audio_rel = str(params.get("audio_path") or "").strip()
    try:
        audio_path, sources = resolve_lip_sync_inputs(job["project_id"], params)
    except LipSyncInvalid as exc:
        raise CompositionJobInvalid(str(exc)) from exc

    out_mp4 = outputs / f"{job['id']}-lipsync.mp4"
    src_video_rel = str(params.get("source_video") or "").strip()
    src_img_raw = str(params.get("source_image") or "").strip()

    if src_video_rel:
        src_video = sources["video"]
        argv = [
            ffmpeg, "-hide_banner", "-y",
            "-i", str(src_video),
            "-i", str(audio_path),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", COMPOSE_PRESET,
            "-crf", str(COMPOSE_CRF), "-pix_fmt", "yuv420p",
            *AAC_ENCODER, "-shortest", str(out_mp4),
        ]
        expected: dict = {"audio": True, "format": "mp4"}
        source_kind = "video"
        source_rel = src_video_rel
    else:
        src_img = sources["image"]
        argv = [
            ffmpeg, "-hide_banner", "-y",
            "-loop", "1", "-i", str(src_img),
            "-i", str(audio_path),
            "-c:v", "libx264", "-tune", "stillimage",
            "-preset", COMPOSE_PRESET, "-crf", str(COMPOSE_CRF),
            "-pix_fmt", "yuv420p",
            "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
            *AAC_ENCODER, "-shortest", str(out_mp4),
        ]
        expected = {"width": 1280, "height": 720, "audio": True, "format": "mp4"}
        source_kind = "image"
        source_rel = src_img_raw

    return RunSpec(
        runner="ffmpeg",
        argv=argv,
        cwd=outputs,
        expected=[out_mp4],
        media="video",
        meta={
            "composition_id": 0,
            "operation": "lip_sync",
            "source_kind": source_kind,
            "source_path": source_rel,
            "audio_path": audio_rel,
            "expected": expected,
        },
    )


def build(job, params: dict, outputs: Path) -> RunSpec:
    ffmpeg = shutil.which(FFMPEG_BIN)
    if not ffmpeg:
        raise RunnerUnavailable(
            f"找不到 ffmpeg（{FFMPEG_BIN}）；装好 FFmpeg 或设置 FASTVIDEO_FFMPEG")
    if str(params.get("operation") or "") == "lip_sync" or job["model_code"] == "ffmpeg-lipsync-1":
        return _build_lip_sync(job, params, outputs, ffmpeg)
    composition_id = int(params.get("composition_id") or 0)
    if composition_id <= 0:
        raise CompositionJobInvalid("合成作业缺少 composition_id")
    # 只读库，不写：时间线在建成片行时就冻结了，执行期不再改
    from repositories.compositions import compositions
    row = compositions.get(composition_id)
    if row is None:
        raise CompositionJobInvalid(f"成片记录 #{composition_id} 不在了")
    if int(row["project_id"]) != int(job["project_id"]):
        raise CompositionJobInvalid("成片记录不属于这条作业的项目")
    try:
        timeline = json.loads(row["timeline_json"] or "{}")
        frozen_params = json.loads(row["params_json"] or "{}")
    except ValueError as exc:
        raise CompositionJobInvalid("成片记录里的时间线读不出来") from exc

    if timeline.get("project_id", row["project_id"]) != row["project_id"]:
        raise CompositionJobInvalid("成片时间线与项目不符")
    if (timeline.get("schema") == validators.TIMELINE_SCHEMA
            and timeline.get("episode", {}).get("id") != row["episode_id"]):
        raise CompositionJobInvalid("成片时间线与分集不符")
    shots = timeline.get("shots") or []
    if not shots:
        raise CompositionJobInvalid("时间线里没有镜头")
    width = int(params.get("width") or frozen_params.get("width") or 1280)
    height = int(params.get("height") or frozen_params.get("height") or 720)
    fps = int(params.get("fps") or frozen_params.get("fps") or 24)
    if width % 2 or height % 2 or not (320 <= width <= 3840) or not (320 <= height <= 2160):
        raise CompositionJobInvalid(f"分辨率 {width}×{height} 不合法（宽高须为偶数）")
    if not (1 <= fps <= 60):
        raise CompositionJobInvalid(f"帧率 {fps} 不合法")

    # 补帧开着时，这一次合成要按**源帧率**编码，把 16→24 那一步交给 RIFE。
    is_animatic = any((shot.get("video") or {}).get("media_kind") == "image" for shot in shots)
    encode_fps: float = float(fps)
    interp_plan: dict | None = None
    decision = (
        {"run": False, "reason": "animatic 静态预演模式不跑 RIFE 补帧"}
        if is_animatic else interpolate.plan(float(fps))
    )
    if decision.get("run"):
        rates: list[tuple[int, float | None]] = []
        for shot in shots:
            shot_path = resolve_artifact((shot.get("video") or {}).get("path") or "")
            if shot_path is None:
                continue                     # verify_inputs 刚查过，这里是双保险
            try:
                rate, _frames = validators.probe_fps(shot_path)
            except MediaInvalid as exc:
                raise interpolate.InterpolateUnavailable(
                    f"第 {shot.get('seq')} 镜读不出帧率，补帧不做：{exc.message}") from exc
            rates.append((int(shot.get("seq") or 0), rate))
        distinct = sorted({round(r, 3) for _s, r in rates if r})
        if len(distinct) > 1:
            raise interpolate.InterpolateUnavailable(
                "镜头帧率不一致（现测 %s），补帧需要一个统一的源帧率；"
                "要么把这批镜头统一到同一帧率，要么显式设 "
                "FASTVIDEO_COMPOSE_INTERPOLATE=0 退回复制帧" % "、".join(map(str, distinct)))
        # RIFE 只增加帧。降帧直接用 FFmpeg 的目标帧率编码，保留时长与音轨。
        if len(distinct) == 1 and float(fps) - distinct[0] > 0.01:
            encode_fps = distinct[0]
            interp_plan = {"from_fps": encode_fps, "to_fps": float(fps),
                           "shots": len(rates)}
        elif len(distinct) == 1 and distinct[0] - float(fps) > 0.01:
            decision = {"run": False, "reason": "downsample"}

    try:
        validators.verify_inputs(timeline)
    except MediaInvalid as exc:
        raise CompositionJobInvalid(f"合成前检查：{exc.message}") from exc

    concat_path = outputs / f"{job['id']}-inputs.txt"
    shot_targets: list[tuple[dict, Path]] = []
    # concat 解复用器假定各输入参数一致。中途变分辨率会重建滤镜图，
    # 让混音从头开始，甚至出现 MP4 标称时长正确、实际解码音频重复。
    sizes = {(s["video"].get("width"), s["video"].get("height")) for s in shots}
    per_shot = is_animatic or len(sizes) > 1 or any(s["video"].get("has_audio") for s in timeline["shots"])
    for shot in shots:
        vinfo = shot.get("video") or {}
        rel = vinfo.get("path") or ""
        target = (resolve_artifact(rel) if vinfo.get("source_root", "jobs") == "jobs"
                  else resolve_timeline_media(vinfo))
        if target is None:                       # verify_inputs 刚查过，这里是双保险
            raise CompositionJobInvalid(f"第 {shot.get('seq')} 镜的媒体文件不在了")
        shot_targets.append((shot, target))
        trim_in_ms = max(0, int(shot.get("trim_in_ms") or 0))
        trim_out_ms = max(0, int(shot.get("trim_out_ms") or 0))
        transition = str(shot.get("transition") or "cut")
        if trim_in_ms > 0 or trim_out_ms > 0 or transition in ("crossfade", "fade_black"):
            per_shot = True
    if not per_shot:
        lines = [concat_line(target) for _, target in shot_targets]
        concat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    output = outputs / f"{job['id']}-compose.mp4"
    receipt = outputs / f"{job['id']}-compose.json"
    chains: list[str] = []

    sub_target: Path | None = None
    subtitles = timeline.get("subtitles") or []
    if subtitles:
        subtitle = subtitles[0]
        frozen_text = subtitle.get("text")
        suffix = subtitle.get("suffix")
        sub_path = str(subtitle.get("path") or "")
        # 与 timeline.build 同一套解析规则：`subtitles/` 开头的是成片页上传的，
        # 只认本项目目录；两处写法不一样就会出现"提交时过、跑的时候找不到"
        if isinstance(frozen_text, str) and suffix in (".srt", ".vtt"):
            sub_target = outputs / f"{job['id']}-frozen-subtitles{suffix}"
            sub_target.write_text(frozen_text, encoding="utf-8")
        else:
            sub_target = (resolve_subtitle(int(timeline.get("project_id") or 0), sub_path)
                          if sub_path.startswith("subtitles/") else resolve_artifact(sub_path))
        if sub_target is None:
            raise CompositionJobInvalid("字幕文件不在了")

    spans = placements(shots)
    total_ms = spans[-1].end_ms
    if per_shot:
        argv = [ffmpeg, "-hide_banner", "-y"]
        for shot_item, target in shot_targets:
            vinfo = shot_item.get("video") or {}
            if vinfo.get("media_kind") == "image":
                loop_ms = max(500, int(shot_item.get("raw_duration_ms") or shot_item.get("duration_ms") or 3000))
                argv += ["-loop", "1", "-t", f"{loop_ms / 1000.0:.3f}", "-i", str(target)]
            else:
                argv += ["-i", str(target)]
        video_inputs_count = len(shot_targets)
        # concat 输出按微秒计时。中途再做 xfade 时两端必须同一时基。
        clock = ",settb=AVTB" if any(span.overlap_ms for span in spans) else ""
        for idx, shot in enumerate(shots):
            chains.append(f"[{idx}:v]" + video_filters(shot, width, height, encode_fps) + clock + f"[sv{idx}]")

        merged_label = "[sv0]"
        for idx, span in enumerate(spans[1:], start=1):
            out_label = f"[vm{idx}]"
            if span.overlap_ms:
                chains.append(
                    f"{merged_label}[sv{idx}]xfade=transition=fade:"
                    f"duration={span.overlap_ms / 1000:.3f}:offset={span.start_ms / 1000:.3f}{out_label}"
                )
            else:
                chains.append(f"{merged_label}[sv{idx}]concat=n=2:v=1:a=0{out_label}")
            merged_label = out_label
        if sub_target is not None:
            chains.append(f"{merged_label}{_subtitle_filter(sub_target)}[v]")
        else:
            chains.append(f"{merged_label}null[v]")
    else:
        argv = [ffmpeg, "-hide_banner", "-y",
                "-f", "concat", "-safe", "0", "-i", str(concat_path)]
        video_inputs_count = 1
        video_chain = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
        )
        if sub_target is not None:
            video_chain += "," + _subtitle_filter(sub_target)
        video_chain += "[v]"
        chains.append(video_chain)

    if total_ms <= 0:
        total_ms = int(timeline.get("total_duration_ms") or 0)

    bgm_ducking = bool(
        params.get("bgm_ducking") if "bgm_ducking" in params else frozen_params.get("bgm_ducking", True)
    )
    try:
        audio_inputs, audio_maps, bgm_ducked = audio_args(
            timeline, video_inputs_count=video_inputs_count, bgm_ducking=bgm_ducking,
            independent_levels="audio_gains_db" in frozen_params or bool(timeline.get("foley")), total_ms=total_ms)
    except MediaInvalid as exc:
        raise CompositionJobInvalid(exc.message) from exc
    profile = incremental.profile(timeline, frozen_params, width, height, fps, interp_plan, bgm_ducking)
    argv += ["-filter_complex", ";".join(chains), *audio_inputs, "-map", "[v]", *audio_maps]
    argv += video_codec(encode_fps)
    if profile:
        argv += incremental.force_keys(shots, fps)
    argv += ["-movflags", "+faststart", str(output)]
    audio = timeline.get("audio") or []
    expected = {"width": width, "height": height, "fps": fps,
                "total_duration_ms": total_ms, "audio": bool(audio)}
    return RunSpec(
        runner="ffmpeg", argv=argv, cwd=outputs, expected=[output], media="video",
        meta={"compose_json": str(receipt), "expected": expected,
              "composition_id": composition_id,
              "mode": "animatic" if is_animatic else str(frozen_params.get("mode") or "standard"),
              "bgm_ducking": bgm_ducked,
              "timeline_sha": snapshot_digest(timeline),
              "inputs": len(shots), "audio_inputs": len(audio),
              "force_full": bool(frozen_params.get("force_full")),
              "render_profile": profile, "params_sha": snapshot_digest(frozen_params),
              "transitions": [str(s.get("transition") or "cut") for s in shots],
              # 补帧计划交给 worker：这一段跑在 ffmpeg 之后、post_check 之前。
              # 不补帧时是 None，worker 那一步整个跳过，行为与加这道之前逐字一致。
              "interp": interp_plan,
              "interp_skip": None if interp_plan or not COMPOSE_INTERPOLATE
                            else decision.get("reason")},
    )


def post_check(spec: RunSpec) -> dict:
    """ffprobe 复核最终文件；通过就把回执写到 outputs/ 下（原子替换）。"""
    expected = spec.meta.get("expected") or {}
    try:
        info = validators.verify_output(spec.expected[0], expected)
    except MediaInvalid as exc:
        raise MediaInvalid(f"合成结果没通过验收：{exc.message}") from exc
    # 帧率这道以前没人查：只查分辨率、编码、时长与音轨，于是"声明 24fps、
    # 实际是复制帧"一直过得去。加了补帧之后这一条就是它的验收闸门——
    # 补没补上，看的是文件里真实的平均帧率，不是参数里写的那个。
    want_fps = expected.get("fps")
    got_fps, got_frames = validators.probe_fps(spec.expected[0])
    if want_fps and (not got_fps or abs(float(want_fps) - got_fps) > 0.5):
        raise MediaInvalid(
            f"合成结果的平均帧率是 {got_fps or '读不出来'}，要求 {want_fps}；"
            + ("补帧那一道没生效" if spec.meta.get("interp") else "编码帧率不对"))
    info = {**info, "avg_fps": got_fps, "frames": got_frames}
    # 增量分支已经对拼接结果逐包核对。历史成片读取和对口型预览不走新输出门禁。
    if (spec.meta.get("mode") == "standard" and expected.get("audio")
            and (spec.meta.get("render") or {}).get("mode") != "incremental"):
        try:
            packets.check_audio_clock(spec.expected[0])
        except packets.UnsafeCut as exc:
            raise MediaInvalid(f"合成结果没通过验收：{exc}") from exc
    # 排队期间和 FFmpeg 运行期间均可能改判或换文件。回执写入前再确认这一版仍可交付。
    if spec.meta.get("composition_id"):
        from repositories.compositions import compositions

        row = compositions.get(spec.meta["composition_id"])
        try:
            timeline = json.loads(row["timeline_json"]) if row else None
        except (TypeError, ValueError):
            timeline = None
        if not timeline or snapshot_digest(timeline) != spec.meta.get("timeline_sha"):
            raise MediaInvalid("合成期间时间线已变更，请重新发起合成")
        validators.verify_inputs(timeline, probe=False)
    # 注意这里先判原始字符串再构造 Path：`Path("")` 会变成 `.`，
    # 于是 `if str(receipt)` 对空值也是真，接着 `.with_suffix(".json.tmp")`
    # 就在根目录上炸成 ValueError。生产路径永远带回执，所以这颗雷一直埋着；
    # 新加的帧率用例把它踩了出来。
    raw_receipt = str(spec.meta.get("compose_json") or "").strip()
    if raw_receipt:
        receipt = Path(raw_receipt)
        payload = {
            "schema": 1,
            "composition_id": spec.meta.get("composition_id"),
            "timeline_sha256": spec.meta.get("timeline_sha"),
            "inputs": spec.meta.get("inputs"),
            "audio_inputs": spec.meta.get("audio_inputs"),
            "transitions": spec.meta.get("transitions") or [],
            "mode": spec.meta.get("mode"),
            "bgm_ducking": bool(spec.meta.get("bgm_ducking")),
            "expected": expected,
            "observed": info,
            "render": spec.meta.get("render"),
        }
        tmp = receipt.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, receipt)
    return info


def _subtitle_filter(path: Path) -> str:
    # subtitles 滤镜按 FFmpeg 的滤镜转义处理：反斜杠、冒号、单引号都要转
    text = str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    return f"subtitles='{text}'"
