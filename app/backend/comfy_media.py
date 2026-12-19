"""按节点和介质类型选择成品，先完整验证再原子发布。"""
from pathlib import Path
import subprocess

from config import FFMPEG_BIN
from composition import validators


def select_video(entry: dict, selected: str) -> dict | None:
    candidates = {}
    for key, node in (entry.get("outputs") or {}).items():
        if (selected and key != selected) or not isinstance(node, dict):
            continue
        for field in ("videos", "gifs", "images"):
            for item in node.get(field) or []:
                if not isinstance(item, dict) or item.get("type", "output") != "output":
                    continue
                name = str(item.get("filename") or "")
                if name.lower().endswith(".mp4"):
                    candidates[(item.get("subfolder", ""), name)] = item
    if len(candidates) > 1:
        raise ValueError("工作流产出多个视频，请用 output_node 选择单个成片节点")
    return next(iter(candidates.values()), None)


def receive_video(path: Path, blob: bytes) -> dict:
    if blob[4:8] != b"ftyp":
        raise ValueError("回收的视频不是 MP4")
    tmp = path.with_suffix(".mp4.part")
    try:
        tmp.write_bytes(blob)
        info = validators.inspect(tmp, demuxer="mov", timings=True)
        if not info["has_video"] or info["video_codec"] != "h264":
            raise ValueError("请将工作流输出设为 H.264 MP4")
        if not 100 <= (info["duration_ms"] or 0) <= 120000 or not 0 < (info["width"] or 0) * (info["height"] or 0) <= 8192**2:
            raise ValueError("视频时长或尺寸无效，单镜时长需在 0.1～120 秒")
        subprocess.run([FFMPEG_BIN, "-nostdin", "-v", "error", "-xerror", "-abort_on", "empty_output_stream",
                        "-protocol_whitelist", "file", "-threads", "2", "-f", "mov", "-i", str(tmp),
                        "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-"],
                       check=True, timeout=120, capture_output=True)
        tmp.replace(path)
        return info
    except (validators.MediaInvalid, subprocess.SubprocessError) as exc:
        raise ValueError("MP4 画面或音轨未能完整解码") from exc
    finally:
        tmp.unlink(missing_ok=True)
