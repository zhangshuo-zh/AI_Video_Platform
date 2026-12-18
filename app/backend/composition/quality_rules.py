"""从冻结时间线和实际媒体测量生成可定位的检查结果。提示需要人工判断，不能等同于退回。"""
from __future__ import annotations

import re
from bisect import bisect_right
from unicodedata import east_asian_width

from .subtitles import cue_intervals
from .timing import placements

SECTIONS = {"integrity": "文件与工程素材", "picture": "黑场与静帧", "sound": "声音",
            "timing": "时长与同步", "subtitles": "字幕", "cuts": "镜头衔接"}
LIMIT = 200


class Report:
    def __init__(self):
        self.sections = {key: {"key": key, "label": label, "summary": "未检查", "status": "skipped"}
                         for key, label in SECTIONS.items()}
        self.findings: list[dict] = []
        self.errors = self.warnings = 0
        self.metrics: dict = {}
        self.spans: list[tuple[int, int, int]] = []
        self.ends: list[int] = []

    def checked(self, key, summary):
        section = self.sections[key]
        section["summary"] = summary
        if section["status"] == "skipped":
            section["status"] = "pass"

    def add(self, key, code, title, detail, start=None, end=None, *, error=False):
        severity = "error" if error else "warning"
        if error:
            self.errors += 1
        else:
            self.warnings += 1
        if self.sections[key]["status"] != "error":
            self.sections[key]["status"] = severity
        if len(self.findings) >= LIMIT:
            return
        seqs: list[int] = []
        if start is not None:
            for i in range(bisect_right(self.ends, start), len(self.spans)):
                left, right, seq = self.spans[i]
                if left >= (end or start + 1) or len(seqs) >= 12:
                    break
                if right > start:
                    seqs.append(seq)
        self.findings.append(dict(section=key, severity=severity, code=code, title=title,
                                  detail=detail, start_ms=start, end_ms=end, shots=seqs))

    def export(self):
        return {"sections": list(self.sections.values()), "metrics": self.metrics,
                "errors": self.errors, "warnings": self.warnings,
                "truncated": self.errors + self.warnings > len(self.findings), "findings": self.findings}

    def cuts(self, timeline):
        shots = timeline["shots"]
        spans = placements(shots)
        self.spans = [(p.start_ms, p.end_ms, s["seq"]) for p, s in zip(spans, shots, strict=True)]
        self.ends = [p.end_ms for p in spans]
        self.checked("cuts", f"{len(shots)} 镜 · {len(shots)-1} 个切点 · {sum(p.overlap_ms > 0 for p in spans)} 处叠化")
        # 只比较同一资产的形态编号，报告不泄露资产名、ID 或提示词。
        for i, shot in enumerate(shots[1:], 1):
            left = _forms(shots[i-1])
            right = _forms(shot)
            changed = sum(left[k] != right[k] for k in left.keys() & right.keys())
            if changed:
                self.add("cuts", "variant", "相邻镜头形态变化", f"{changed} 项共用资产的指定形态不同，请对照切点。",
                         max(0, spans[i].start_ms - 300), min(spans[-1].end_ms, spans[i-1].end_ms + 300))

    def subtitles(self, timeline, duration):
        subs = timeline.get("subtitles") or []
        text = subs[0].get("text") if subs else timeline.get("draft_srt")
        if not text and not subs:
            self.sections["subtitles"]["summary"] = "未附字幕"
            return
        cues, invalid = cue_intervals(text or "")
        source = "烧录字幕" if subs else "工程字幕"
        self.checked("subtitles", f"{source} · {len(cues)} 条有效时间轴")
        if invalid or not cues:
            self.add("subtitles", "invalid", "字幕时间轴异常", f"{source}有 {invalid or 1} 处无法解析或出点不晚于入点。")
        previous_end = 0
        for i, cue in enumerate(cues, 1):
            start, end = cue["start_ms"], cue["end_ms"]
            label = f"{source}第 {i} 条"
            if start >= duration or end > duration + 50:
                self.add("subtitles", "overflow", "字幕超出片尾", f"{label}结束于 {end/1000:.3f} 秒。", start, end)
            if start < previous_end:
                self.add("subtitles", "overlap", "字幕时间重叠", f"{label}与前面的字幕同时显示。", start, min(end, previous_end))
            previous_end = max(end, previous_end)
            lines = re.sub(r"<[^>\n]{0,200}>", "", cue["text"]).strip().splitlines()
            if not lines:
                self.add("subtitles", "empty", "字幕内容为空", label, start, end)
            elif len(lines) > 2 or any(sum(2 if east_asian_width(c) in "FW" else 1 for c in line) > 42
                                       for line in lines):
                self.add("subtitles", "layout", "字幕排版需复核", f"{label}超过两行或单行较长，请看片核对安全区。", start, end)

    def media(self, timeline, params, info, scan):
        self.metrics.update({k: v for k, v in info.items() if k not in ("format", "audio_codecs")})
        self.metrics.update({k: v for k, v in scan.items() if k != "events"})
        expected = timeline["total_duration_ms"]
        duration = info.get("video_duration_ms") or info["duration_ms"]
        self.metrics["expected_ms"] = expected
        self.checked("timing", f"视频 {duration/1000:.3f} 秒 · 时间线 {expected/1000:.3f} 秒")
        if abs(duration - expected) > max(120, 2000 / (info.get("fps") or 24)):
            self.add("timing", "length", "成片与时间线时长不符", f"相差 {abs(duration-expected)} 毫秒。", error=True)
        if params.get("fps") and abs((info.get("fps") or 0) - params["fps"]) > .1:
            self.add("timing", "fps", "成片帧率与设定不一致", f"目标 {params['fps']} fps，请核对编码设置。")
        if not scan["decoded"]:
            self.add("integrity", "decode", "全片解码未完成", "核对文件和本机解码环境后重检。", error=True)
            return
        frames = scan["decoded_frames"]
        self.checked("picture", f"已逐帧解码 {frames} 帧 · {info['width']} × {info['height']}")
        if info.get("frames") and frames != info["frames"]:
            self.add("integrity", "frames", "解码帧数异常", f"解码 {frames} 帧，文件标记 {info['frames']} 帧。", error=True)
        if info["has_audio"]:
            self.sound(info, scan, duration)
        elif timeline.get("audio"):
            self.add("sound", "missing_audio", "缺少音轨", "时间线已登记音频，请核对混音。", error=True)
        else:
            self.sections["sound"]["summary"] = "时间线未配置音轨"
        for event in scan["events"]:
            start, end = event["start_ms"], event["end_ms"]
            kind = event["kind"]
            if kind == "freeze" and timeline.get("mode") == "animatic":
                continue
            key, title = {"black": ("picture", "连续黑场"), "freeze": ("picture", "疑似静帧"),
                          "silence": ("sound", "长时间静音")}[kind]
            self.add(key, kind, title, f"持续 {(end-start)/1000:.2f} 秒，请确认是否符合设计。", start, end)

    def sound(self, info, scan, duration):
        peak, mean = scan["max_db"], scan["mean_db"]
        self.checked("sound", f"平均 {mean:.1f} dBFS · 峰值 {peak:.1f} dBFS")
        if peak >= -.1:
            self.add("sound", "peak", "峰值接近满幅", "请试听有无爆音或失真，并检查混音增益。")
        if mean < -35:
            self.add("sound", "quiet", "整体音量偏低", "平均电平低于 −35 dBFS，请试听对白与环境声。")
        audio_duration = info.get("audio_duration_ms")
        if audio_duration is None:
            self.add("timing", "no_duration", "未取得音轨时长", "请人工核对片头和片尾。")
            return
        offset = (info.get("audio_start_time_ms") or 0) - (info.get("video_start_time_ms") or 0)
        tail = offset + audio_duration - duration
        self.metrics.update(av_start_ms=offset, av_end_ms=tail)
        if max(abs(offset), abs(tail)) > 120:
            self.add("timing", "av", "音画轨道边界不齐", f"声音相对画面起点 {offset:+} 毫秒，终点 {tail:+} 毫秒。")


def _forms(shot):
    return {a["id"]: sorted(v["id"] for v in a.get("variants") or [])
            for a in shot.get("continuity_assets") or []}
