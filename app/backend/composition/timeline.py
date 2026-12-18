"""成片时间线：把一集的镜头与音频冻结成一份可复算的快照（阶段 D）。

这一层只读库与盘上的文件，不写任何状态；写完由 `composition.service` 在同一
事务里落成片行与 Job 行，再把快照交给 worker 去跑 FFmpeg。

五条口径：

1. **镜头顺序就是分镜的 seq**，不重排、不去重；缺号说明分镜本身有问题，
   宁可拒绝也不猜顺序。
2. **成片按素材的实际时长拼接**。分镜时长是计划值，模型产出的片子未必一样长；
   时间线里两个都记（`duration_ms` 实际／`planned_duration_ms` 计划），
   音频起点按实际累计算。计划值不拿来裁切素材——静默截掉画面或冻帧比数字
   对不上更糟；对不上就让界面把两个数并排显示。
3. **采用版优先，未指定时取最新一条成功的视频作业**；失败的更新作业不会顶掉更早的成功产物
   （失败没有产物可合，拿它当"缺片"会误伤已经能用的素材）。
4. **正式取片只用签字覆盖的具体文件**。固定作业、文件下标、摘要和签字。
   预演可用未签的静帧，明确退回、驳回或签字过期的作业不能充当草图。
5. **前置检查连媒体一起验**：每个镜头文件都要 ffprobe 读得出来、有视频流、
   时长有效；读不出来的片子不进时间线，原因照原话回给发起人。
"""
from __future__ import annotations

import jobfiles
from config import COMPOSE_MAX_SHOTS
from composition import validators
from composition.timing import (crossfade_overlap_ms as crossfade_overlap_ms,
                                layout as _shot_timeline_layout)
from composition.versions import load_copy
from composition.sources import animatic_images, freeze_shot, pinned_video
from repositories.audio import clips
from repositories.content import episodes, shots
from repositories.jobs import jobs as job_repo


class CompositionInvalid(Exception):
    """合成前置条件不成立。`reasons` 是一次说清的全部问题。"""

    def __init__(self, message: str, reasons: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.reasons = reasons or [message]


def build(project_id: int, episode_id: int, *,
          require_approved: bool = True,
          subtitle_path: str | None = None,
          shot_jobs: dict[int, int] | None = None,
          mode: str = "standard", cut_copy: dict | None = None) -> dict:
    """生成一份时间线快照。任何前置不成立都抛 `CompositionInvalid`。

    `shot_jobs` 是"这一镜到底用哪条作业"的显式钉法（键 shot_id，值 job_id）。
    产线必须传它：产线签的是**某一条**作业的产物，而成片默认取"最新成功"——
    产线跑到一半有人手抽重生成一镜，最新成功就不是产线签过的那条了。
    传了 `shot_jobs` 就只认钉住的那几条：钉的作业没签、不存在、不属于这一镜，
    一律进 reasons 点名，不退回"最新的那条"（那正是要防的静默替换）。
    手动成片不传，按本集采用版或最新成功取片。
    """
    episode = episodes.get(episode_id)
    if episode is None or episode["project_id"] != project_id:
        raise CompositionInvalid("这一集不属于该项目")
    shot_rows = shots.list_by_episode(episode_id)
    if not shot_rows:
        raise CompositionInvalid("这一集还没有镜头；先去创作中心把分镜建起来")
    if len(shot_rows) > COMPOSE_MAX_SHOTS:
        raise CompositionInvalid(
            f"这一集有 {len(shot_rows)} 个镜头，超过单次合成上限 "
            f"{COMPOSE_MAX_SHOTS}；请先拆分成多集")

    pinned = shot_jobs if shot_jobs is not None else None
    # "这一镜用哪条视频"只有一个出处：与分镜列表那枚「源已变」共用同一条选择器，
    # 否则界面说没事、这里却把这一镜拒掉（见 jobs.working_videos）。
    jobs_by_shot = {} if pinned is not None else job_repo.working_videos(
        episode_id)
    copy = None
    if cut_copy is not None:
        if pinned is not None or mode != "standard":
            raise CompositionInvalid("工作副本仅用于手动正式合成")
        try:
            copy = load_copy(project_id, episode_id, cut_copy, shot_rows)
            shot_rows, jobs_by_shot = copy.overlay(shot_rows, jobs_by_shot)
        except ValueError as exc:
            raise CompositionInvalid(str(exc)) from exc
    reasons: list[str] = []
    timeline_shots: list[dict] = []
    # 这一集要用到的作业、签字、被引用的资产，先各一次读齐。
    # 原来循环里逐镜 `job_repo.get()` ＋逐镜问签字 ＋判过期时逐资产回库：
    # 13 镜一集就是几十趟回库，而"发起合成"是一天点几十次的动作。
    from services import job_source_stale
    from services.artifact_state import load_artifact_states
    from services.jobs_pkg.source import load_shot_references

    if pinned is not None:
        wanted = sorted({int(v) for v in pinned.values() if v})
        jobs_by_id = job_repo.get_many(wanted, with_derived=False)
    else:
        jobs_by_id = {int(job["id"]): job for job in jobs_by_shot.values()}
    states = load_artifact_states(jobs_by_id.values(), project_id=project_id, verify=True)
    loaded_assets, loaded_variants = load_shot_references(shot_rows, project_id)
    by_shot = {row["id"]: row for row in shot_rows}
    stale = {job["id"] for job in jobs_by_id.values() if job["shot_id"] in by_shot
             and job_source_stale(job, by_shot[job["shot_id"]], loaded_assets, loaded_variants,
                                  state=states[job["id"]])}
    images = {}
    if mode == "animatic" and pinned is None:
        covered = {job["shot_id"] for job in jobs_by_id.values()
                   if job["id"] not in stale and states[job["id"]].approved}
        missing = {sid: row for sid, row in by_shot.items() if sid not in covered}
        images = animatic_images(project_id, episode_id, missing, loaded_assets, loaded_variants)
        states.update({job["id"]: state for job, state in images.values()})

    for shot in shot_rows:
        shot_id = int(shot["id"])
        try:
            if pinned is not None:
                job = pinned_video(project_id, episode_id, shot, jobs_by_id.get(int(pinned.get(shot_id) or 0)))
                selection = "pipeline"
            else:
                job = jobs_by_shot.get(shot_id)
                selection = ("history" if copy and shot_id in copy.kept else
                             "adopted" if shot["adopted_video_json"] else "auto")
            timeline_shots.append(freeze_shot(
                shot, job, selection=selection, animatic=mode == "animatic", require_approved=require_approved,
                stale=stale, states=states, image=images.get(shot_id), assets=loaded_assets, variants=loaded_variants))
        except ValueError as exc:
            reasons.append(str(exc))

    # 这里**不提前抛**：音频素材缺失与镜头缺片是同一次发起的两半，
    # 分两次说等于让人改完一轮再撞第二轮。攒到下面一起报。
    audio_rows = clips.list(project_id, None, episode_id)
    audio: list[dict] = []
    starts, total_ms = _shot_timeline_layout(timeline_shots)
    for item in timeline_shots:
        item["start_ms"] = starts[item["shot_id"]]
    if copy and copy.reuse_audio:
        try:
            audio = copy.audio(starts)
        except (ValueError, validators.MediaInvalid) as exc:
            reasons.append(str(exc))
    for row in ([] if copy and copy.reuse_audio else audio_rows):
        if row["status"] != "ready":
            continue
        audio_source = {"source_root": "files" if (row["path"] or "").startswith("audio/") else "jobs",
                  "path": row["path"]}
        target = validators.resolve_timeline_audio(project_id, audio_source)
        if target is None:
            reasons.append(f"音频素材 #{row['id']} 已就绪，但文件不在了")
            continue
        start_ms = 0 if row["kind"] == "music" else starts.get(row["shot_id"], 0)
        aud_dur = row["duration_ms"]
        if not aud_dur:
            try:
                audio_info = validators.inspect(target)
                if not audio_info["has_audio"]:
                    raise validators.MediaInvalid("文件中没有声音轨道")
                aud_dur = audio_info.get("duration_ms")
            except validators.MediaInvalid as exc:
                reasons.append(f"音频素材 #{row['id']} 无法使用，{exc.message}")
                continue
        try:
            checksum = validators.media_digest(target)
        except validators.MediaInvalid as exc:
            reasons.append(f"音频素材 #{row['id']} {exc.message}")
            continue
        audio.append({
            "clip_id": int(row["id"]),
            "kind": row["kind"],
            "speaker": row["speaker"],
            **audio_source,
            "sha256": checksum,
            "shot_id": row["shot_id"],
            "start_ms": start_ms,
            "duration_ms": aud_dur,
            "bytes": target.stat().st_size,
        })

    if reasons:
        raise CompositionInvalid("合成前检查没过：", reasons)

    from composition import subtitles as subtitle_tools

    subtitles = []
    if copy and copy.reuse_subtitles:
        if subtitle_path:
            raise CompositionInvalid("请选择沿用历史字幕或指定当前字幕")
        subtitles = copy.timeline.get("subtitles", [])
        if subtitles and (not validators.subtitle_filter_available() or not subtitles[0].get("text")):
            raise CompositionInvalid("字幕快照或烧录滤镜不可用，请改用当前字幕")
    elif subtitle_path:
        # 两个来源：`subtitles/` 开头是成片页上传的字幕（只认本项目那一份），
        # 其余按 Job 产物解析（历史上字幕可能跟着某条作业进来）。
        if subtitle_path.startswith("subtitles/"):
            target = jobfiles.resolve_subtitle(project_id, subtitle_path)
        else:
            owner, _, _ = subtitle_path.partition("/")
            source_id = int(owner) if owner.isascii() and owner.isdecimal() else 0
            source = job_repo.get(source_id) if 0 < source_id <= 2**63 - 1 else None
            target = (jobfiles.resolve_artifact(subtitle_path)
                      if source is not None and source["project_id"] == project_id else None)
        if target is None:
            raise CompositionInvalid(f"字幕文件不在了或不属于这个项目：{subtitle_path}")
        # 先问这台机器能不能烧，再决定要不要排 Job：不带 libass 的 FFmpeg 连
        # `subtitles` 滤镜都没有，排下去只会得到一条失败作业和一肚子垃圾日志。
        if not validators.subtitle_filter_available():
            raise CompositionInvalid(
                "这台机器的 FFmpeg 没有 subtitles 滤镜，烧不了字幕；"
                "要装带 libass 的构建（如 `brew install ffmpeg --with-libass` "
                "或换 johnvansickle 静态包）后再发起")
        try:
            subtitles.append(subtitle_tools.snapshot(target, subtitle_path))
        except subtitle_tools.SubtitleInvalid as exc:
            raise CompositionInvalid(exc.message) from exc

    if copy and copy.reuse_subtitles:
        draft_srt = copy.timeline.get("draft_srt", "")
    else:
        draft_srt = "" if subtitles else subtitle_tools.srt_for_shots(timeline_shots, audio_rows, fill_missing=None)
    return {
        "schema": validators.TIMELINE_SCHEMA,
        "mode": mode,
        "project_id": int(project_id),
        "episode": {
            "id": int(episode_id),
            "seq": int(episode["seq"]),
            "title": episode["title"],
        },
        "shots": timeline_shots,
        "transitions": [s.get("transition") or "cut" for s in timeline_shots],
        "audio": audio,
        "subtitles": subtitles,
        # 未烧录的工程包也只引用提交时的台词和切点。此字段不会进入 FFmpeg 烧录链路。
        "draft_srt": draft_srt,
        "total_duration_ms": total_ms,
        # 不填分辨率时合成按它出（见 `majority_size`）；快照一起冻住，事后能复盘
        # "这一版当时是按哪一档尺寸拼的"
        "output_size": majority_size(timeline_shots),
    }


def majority_size(shot_rows: list[dict]) -> dict | None:
    """素材里最常见的那个宽高——**不填分辨率时成片就按它出**，不放大。

    为什么默认要跟着素材走：合成执行器原来写死 1280×720（`COMPOSE_WIDTH/HEIGHT`），
    而本机预览档 FastMetal 真跑出来的一镜是 640×352。2026-11-05 整集连跑量到：
    六条 640×352 的素材拼出来的是 1280×720 的成片、5,622,530 字节——
    等于每次合成都把画面拉大一倍再存一份，**画质不会多一个像素，字节与耗时倒是实打实涨**。
    所以默认改成"与素材同尺寸"；要更大就由人显式填 `width`/`height`。
    取众数而不是取第一镜：一集里混了不同尺寸的素材时，取第一镜会让整集跟着那一镜走。
    """
    counts: dict[tuple[int, int], int] = {}
    for row in shot_rows:
        video = row.get("video") or {}
        width, height = video.get("width"), video.get("height")
        if width and height:
            counts[(int(width), int(height))] = counts.get((int(width), int(height)), 0) + 1
    if not counts:
        return None
    (width, height), hits = max(counts.items(), key=lambda kv: (kv[1], -kv[0][0]))
    return {"width": width, "height": height, "clips": len(counts),
            "same_as": hits, "of": sum(counts.values())}


def _shot_starts(rows: list[dict]) -> dict[int, int]:
    """台词从所属镜头的起点开始。没有镜头关联的素材从 0 开始。"""
    starts, _ = _shot_timeline_layout(rows)
    return starts
