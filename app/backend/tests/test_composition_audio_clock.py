"""混音重建采样时钟与旧片原声复用的回归。"""
import json
from pathlib import Path
import subprocess
import wave

import pytest

from composition import encoding, packets, validators
from config import FFMPEG_BIN, FFPROBE_BIN


def test_mix_keeps_integer_clock_after_limiter(tmp_path, monkeypatch):
    # 第 189 块从 773905 采样开始。转秒再除以时间基会向下截成 773904。
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, 48000, 0, "NONE", ""))
        out.writeframes(bytes(17 * 48000 * 4))
    monkeypatch.setattr(validators, "resolve_timeline_audio", lambda pid, clip: path)
    tracks = [{"clip_id": i, "kind": "dialogue"} for i in (1, 2, 3)]
    args, maps, _ = encoding.audio_args(
        {"project_id": 1, "audio": tracks}, video_inputs_count=0, bgm_ducking=False,
        independent_levels=True, total_ms=17000,
    )
    target = tmp_path / "mix.m4a"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-nostdin", *args, *maps, str(target)],
                   check=True, timeout=20)
    frames = json.loads(subprocess.check_output([
        FFPROBE_BIN, "-v", "error", "-show_entries", "frame=pts,nb_samples:stream=time_base,duration_ts",
        "-of", "json", str(target),
    ], timeout=15))
    stream = frames["streams"][0]
    assert stream["time_base"] == "1/48000" and stream["duration_ts"] == 17 * 48000
    offset = 0
    for frame in frames["frames"]:
        assert frame["pts"] == offset
        offset += frame["nb_samples"]
    # 旧版解码器可能保留末帧填充，有效时长由上方 duration_ts 精确核实。
    assert 0 <= offset - 17 * 48000 < 1024


def test_incremental_rejects_irregular_internal_aac_but_preserves_short_tail(tmp_path):
    def probe(duration):
        def execute(cmd, _label):
            report = Path(cmd[cmd.index("-o") + 1])
            report.write_text(
                "packet|stream_index=0|pts=0|dts=0|duration=1|flags=K_|data_hash=SHA256:v\n"
                "packet|stream_index=1|pts=-1024|duration=1024|data_hash=SHA256:head\n"
                f"packet|stream_index=1|pts=0|duration={duration}|data_hash=SHA256:a\n"
                f"packet|stream_index=1|pts={duration}|duration={2048-duration}|data_hash=SHA256:b\n"
                "packet|stream_index=1|pts=2048|duration=512|discard_padding=512|data_hash=SHA256:tail\n"
                "stream|index=0|codec_name=h264|time_base=1/24|extradata_hash=SHA256:v\n"
                "stream|index=1|codec_name=aac|time_base=1/48000|sample_rate=48000\n"
            )
            return ""

        return packets.probe(tmp_path / "base.mp4", [1], 24, tmp_path, execute)

    assert probe(1024).short_aac_tail
    with pytest.raises(packets.UnsafeCut, match="AAC 中间包"):
        probe(1023)


def test_standard_output_checks_interior_aac_before_writing_receipt(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from composition import ffmpeg_runner

    receipt = tmp_path / "receipt.json"
    spec = SimpleNamespace(expected=[tmp_path / "film.mp4"], meta={
        "expected": {"audio": True, "fps": 24}, "mode": "standard", "compose_json": str(receipt)})
    monkeypatch.setattr(validators, "verify_output", lambda *_: {"audio_codecs": ["aac"]})
    monkeypatch.setattr(validators, "probe_fps", lambda *_: (24, 1248))
    count = 0
    duration = 1023

    def probe(cmd, **kwargs):
        nonlocal count
        count += 1
        assert cmd[cmd.index("-select_streams") + 1] == "a:0"
        kwargs["stdout"].write((
            "packet|pts=-1024|duration=1024\n"
            f"packet|pts=0|duration={duration}\n"
            f"packet|pts={duration}|duration={2048-duration}\n"
            "packet|pts=2048|duration=512\n"
            "stream|codec_name=aac|sample_rate=48000|time_base=1/48000\n"
        ).encode())
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", probe)
    with pytest.raises(validators.MediaInvalid, match="AAC 中间包"):
        ffmpeg_runner.post_check(spec)
    assert not receipt.exists()
    duration = 1024
    ffmpeg_runner.post_check(spec)
    assert receipt.exists() and count == 2
    # 增量拼接已核对所有包，不重复全片扫描。无声、预演和对口型也不套用正式混音规则。
    spec.meta["render"] = {"mode": "incremental"}
    ffmpeg_runner.post_check(spec)
    spec.meta.pop("render")
    spec.meta["mode"] = "animatic"
    ffmpeg_runner.post_check(spec)
    spec.meta.pop("mode")
    ffmpeg_runner.post_check(spec)
    spec.meta["mode"] = "standard"
    spec.meta["expected"]["audio"] = False
    ffmpeg_runner.post_check(spec)
    assert count == 2
