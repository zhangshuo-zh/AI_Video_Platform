"""AAC 编码与 MP4 原音轨复制。复制路径不经过解码或重编码。"""
from collections.abc import Callable
import re

# 9.1 默认 nmr 在 44.1 kHz 单声道、192 kbps 从静音切到对白时可卡住。
# 明确沿用原有的 twoloop，保留各调用点的码率、声道和采样率。
AAC_ENCODER = ("-c:a", "aac", "-aac_coder", "twoloop")


def short_tail(packet: str, stream: dict[str, str]) -> bool:
    """ffprobe compact 的 AAC 末包。只认时长已经扣过尾填充的 1024 采样帧。"""
    if stream.get("codec_name") != "aac" or stream.get("time_base") != "1/" + stream.get("sample_rate", ""):
        return False
    duration = re.search(r"\|duration=(\d+)(?:\||$)", packet)
    padding = re.search(r"[|:]discard_padding=(\d+)(?:\||$)", packet)
    if not duration or not padding:
        return False
    samples, discard = int(duration[1]), int(padding[1])
    return samples > 0 and discard > 0 and samples + discard == 1024


def copy_filters(tracks: list[int], ffmpeg: str, run: Callable[[list[str]], str]) -> list[str]:
    """只对短末包轨道去除重复的封装提示。输出仍须逐包核对，包括跳过采样信息。"""
    if not tracks or "side_data" not in run([ffmpeg, "-hide_banner", "-bsfs"]).split():
        return []
    # 9.1 会把 discard_padding 再加回短末包，导致 768+256 变为 1024。
    # 让 MP4 根据原始时间戳和短包时长生成编辑列表。完整末包仍依赖其填充信息。
    return [arg for i in tracks for arg in (f"-bsf:a:{i}", "side_data=remove=skip_samples")]
