"""成片字幕的入口侧校验（阶段 D 的补口）。

只管三件事：文件像不像字幕、多大、落在哪儿。真正的烧录在 `ffmpeg_runner`，
能不能烧由 `validators.subtitle_filter_available()` 说了算——两件事分开，
是因为"上传了一份好字幕"和"这台机器烧得动"是两个独立的事实，
把它们混在一个判断里就会出现"传得上去、合成时才炸"。
"""
from __future__ import annotations

import re
from pathlib import Path

import jobfiles
from composition import validators
from composition.working_timing import working_timing
from config import FFMPEG_BIN
from repositories.audio import clips as audio_repo
from repositories.content import episodes, shots

MAX_SUBTITLE_BYTES = 1024 * 1024      # 字幕是文本；1MB 足够一整集，再多就是传错了东西
ALLOWED_SUFFIXES = (".srt", ".vtt")


class SubtitleInvalid(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def check(filename: str, content: bytes) -> str:
    """验一份字幕，返回规范化后的后缀。不成立就抛 `SubtitleInvalid`。"""
    name = (filename or "").strip().lower()
    suffix = next((s for s in ALLOWED_SUFFIXES if name.endswith(s)), None)
    if suffix is None:
        raise SubtitleInvalid("字幕只收 .srt 或 .vtt；别的格式烧不进画面")
    if not content:
        raise SubtitleInvalid("字幕文件是空的")
    if len(content) > MAX_SUBTITLE_BYTES:
        raise SubtitleInvalid(
            f"字幕超过 {MAX_SUBTITLE_BYTES // 1024}KB；一整集用不了这么多，"
            "请确认传的不是视频或别的东西")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SubtitleInvalid("字幕不是 UTF-8 文本；先用编辑器另存为 UTF-8") from exc
    # 只做"形状"检查：有没有时间轴。语法错了 FFmpeg 会自己报，
    # 在这里当解析器只会多养出一套和 libass 不一样的口径。
    body = text.strip()
    if suffix == ".vtt" and not body.startswith("WEBVTT"):
        raise SubtitleInvalid("WebVTT 第一行要写 WEBVTT")
    if suffix == ".srt" and "-->" not in text:
        raise SubtitleInvalid("SRT 里没有一条时间轴（少了 `-->` 那行）")
    return suffix


_TIMESTAMP = r"(?:[0-9]{2,6}:)?[0-5][0-9]:[0-5][0-9][.,][0-9]{3}"
_CUE_LINE = re.compile(rf"^({_TIMESTAMP})\s+-->\s+({_TIMESTAMP})(?:\s.*)?$")


def _timestamp_ms(value: str) -> int:
    whole, fraction = value.replace(",", ".").split(".")
    seconds = 0
    for part in whole.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds * 1000 + int(fraction)


def read_checked(target: Path) -> tuple[bytes, str]:
    """下载和时间线冻结使用同一份有界读取结果，避免校验后再打开文件。"""
    try:
        with target.open("rb") as stream:
            content = stream.read(MAX_SUBTITLE_BYTES + 1)
    except OSError as exc:
        raise SubtitleInvalid("字幕文件暂时读不到") from exc
    return content, check(target.name, content)


def cue_intervals(text: str) -> tuple[list[dict], int]:
    """冻结、工程字幕与交付检查共用 SRT/VTT 时间解析。坏时间行不进播放器。"""
    invalid = 0
    cues = []
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip().splitlines()
        if not lines or lines[0].split(maxsplit=1)[0] in {"WEBVTT", "NOTE", "STYLE", "REGION"}:
            continue
        for index, line in enumerate(lines[:2]):
            match = _CUE_LINE.fullmatch(line.strip())
            if match:
                start, end = map(_timestamp_ms, match.groups())
                if end > start:
                    cues.append({"start_ms": start, "end_ms": end,
                                 "text": "\n".join(lines[index + 1:])})
                else:
                    invalid += 1
                break
        else:
            invalid += 1
    return sorted(cues, key=lambda cue: cue["start_ms"]), invalid


def snapshot(target: Path, relative_path: str) -> dict:
    """冻结字幕原文和可导航的时间点，保留 FFmpeg 对字幕文本的解释权。"""
    content, suffix = read_checked(target)
    text = content.decode("utf-8-sig")
    cues, _ = cue_intervals(text)
    return {"path": relative_path, "bytes": len(content), "suffix": suffix,
            "text": text, "cues": cues}


def availability() -> dict:
    """这台机器能不能烧字幕，以及不能时该怎么办（界面照这一句显示）。"""
    if validators.subtitle_filter_available():
        return {"supported": True, "hint": ""}
    return {"supported": False,
            "hint": f"这台机器的 FFmpeg（{FFMPEG_BIN}）没有 subtitles 滤镜，"
                    "烧不了字幕；要装带 libass 的构建后才能发起带字幕的合成"}


def _fmt_srt_ts(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _cue_text(value: str | None) -> str:
    # SRT 的空行代表一个时间段结束，不能照搬台词段落中的空行。
    return "\n".join(line.strip() for line in (value or "").splitlines() if line.strip())


def project_cues(project_id: int, path: str) -> list[dict]:
    """工作版预览、字幕校时及工程包输入只读同一项目的文件。"""
    target = jobfiles.resolve_subtitle(project_id, path)
    if target is None or jobfiles.relative(target) != f"subtitles/{project_id}/{target.name}":
        raise SubtitleInvalid("未找到本项目的字幕，请重新选择")
    content, _ = read_checked(target)
    cues, invalid = cue_intervals(content.decode("utf-8-sig"))
    if invalid or not cues or any(not c["text"].strip() for c in cues):
        raise SubtitleInvalid("含无法定位的时间段或空字幕，请修正后重新导入")
    return cues


def project_srt(project_id: int, path: str, total_ms: int) -> str:
    return timed_text(project_cues(project_id, path), total_ms)


def end_limit(metrics: dict) -> int:
    """字幕不能超出画面或容器。旧质检可能只记录了容器时长。"""
    container = metrics.get("duration_ms") or 0
    picture = metrics.get("video_duration_ms") or container
    return min(picture, container) if container else picture


def timed_text(cues: list[dict], total_ms: int, *, vtt: bool = False) -> str:
    """工程字幕和交付版转换共用毫秒时间轴，保留正文中的标点。"""
    def stamp(ms):
        value = _fmt_srt_ts(ms)
        return value.replace(",", ".") if vtt else value

    blocks = []
    for i, cue in enumerate(cues, 1):
        if cue["end_ms"] > total_ms:
            raise SubtitleInvalid(f"第 {i} 条字幕超出片尾，请在剪辑后重新校时")
        blocks.append(f"{i}\n{stamp(cue['start_ms'])} --> {stamp(cue['end_ms'])}\n{cue['text']}")
    return ("WEBVTT\n\n" if vtt else "") + "\n\n".join(blocks) + "\n"


def build_srt_text(project_id: int, episode_id: int, *, fill_missing: bool | None = True) -> str:
    """按实际或计划时长排字幕。None 供工程包使用，仅在整集没有台词时用分镜描述。"""
    ep = episodes.get(episode_id)
    if ep is None or int(ep["project_id"]) != int(project_id):
        raise SubtitleInvalid("创作单元不存在或不属于当前项目")
    shot_rows = shots.list_by_episode(episode_id)
    if not shot_rows:
        raise SubtitleInvalid("这一集还没有分镜，无法生成字幕")

    audio_rows = audio_repo.list(project_id, None, episode_id)
    try:
        timed, _, _ = working_timing(project_id, episode_id, shot_rows)
    except ValueError as exc:
        raise SubtitleInvalid(str(exc)) from exc
    text = srt_for_shots(timed, audio_rows, fill_missing=fill_missing)
    if not text:
        if fill_missing is False:
            raise SubtitleInvalid("本集没有关联到分镜的台词或旁白。请先登记台词，或勾选「无台词时补分镜描述」。")
        raise SubtitleInvalid("分镜缺少可用的台词或描述文本，无法生成字幕")
    return text


def srt_for_shots(shot_rows: list[dict], audio_rows: list, *, fill_missing: bool | None) -> str:
    """用实际入片的起点和时长写字幕，工程包与普通生成使用相同的补文规则。"""
    lines_by_shot: dict[int, list[str]] = {}
    # 音频中心按类型、倒序展示。字幕按登记先后排列，保留同镜多句台词和旁白的顺序。
    for clip in sorted(audio_rows, key=lambda row: row["id"]):
        if "mix_enabled" in clip.keys() and not clip["mix_enabled"]:
            continue
        sid = clip["shot_id"]
        if sid is None or clip["kind"] not in ("dialogue", "narration"):
            continue
        text = _cue_text(clip["text"])
        if text:
            lines_by_shot.setdefault(int(sid), []).append(text)

    if fill_missing is None:
        fill_missing = not any(int(shot["shot_id"]) in lines_by_shot for shot in shot_rows)

    blocks: list[str] = []
    cue_idx = 0
    for shot in shot_rows:
        sid = int(shot["shot_id"])
        start_ms = shot["start_ms"]
        end_ms = start_ms + shot["duration_ms"]
        cue_text = "\n".join(lines_by_shot.get(sid, []))
        if not cue_text and fill_missing:
            cue_text = _cue_text(shot["summary"])
        if cue_text:
            cue_idx += 1
            blocks.append(f"{cue_idx}\n{_fmt_srt_ts(start_ms)} --> {_fmt_srt_ts(end_ms)}\n{cue_text}")

    return "\n\n".join(blocks) + "\n" if blocks else ""


def generate_srt_from_shots(project_id: int, episode_id: int, *, fill_missing: bool = True) -> str:
    """按一集分镜实际/计划时长与台词自动生成 `.srt` 字幕并落盘到项目字幕目录。"""
    raw = build_srt_text(project_id, episode_id, fill_missing=fill_missing).encode("utf-8")
    return jobfiles.save_subtitle(project_id, raw, check("auto.srt", raw))
