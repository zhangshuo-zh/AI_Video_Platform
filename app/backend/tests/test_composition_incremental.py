"""用真实 H.264 文件检查局部合成及降级边界。"""
import json

import pytest

import jobfiles
import worker
from composition import incremental, service
from repositories.jobs import jobs
from test_composition import WID, _approve, _clip, _has_ffmpeg, _signed, stage  # noqa: F401

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


def render(data, **opts):
    comp = service.create(data["project_id"], data["episode_id"], data["user_id"],
                          params={"width": 640, "height": 360, "fps": 24, **opts})
    assert worker.run_once(WID) == comp["job_id"]
    view = service.view(comp["id"])
    assert view["status"] == "succeeded", view["error_message"]
    return view


def replace_last(data, duration=1.0):
    pid, uid = data["project_id"], data["user_id"]
    job = _clip(pid, data["episode_id"], data["shot_ids"][-1], uid, "green", duration)
    _approve(job, pid, uid)


def test_partial_reuses_first_shot_and_retains_receipt(stage):  # noqa: F811
    base = render(_signed(stage))
    assert base["render"]["mode"] == "full"
    replace_last(stage)
    new = render(stage)
    assert new["render"] == {"mode": "incremental", "base_id": base["id"], "base_version": 1,
                              "encoded": [2], "reused": [1], "audio": "none"}, new["render"]
    assert service.view(base["id"]) == base
    assert json.loads(jobs.get(new["job_id"])["resources_json"])["render"] == new["render"]
    assert not list(jobfiles.job_dir(new["job_id"]).rglob("partial-*"))



@pytest.mark.parametrize("case,reason", [
    ("disabled", "已关闭"), ("resized", "参数"), ("timing", "时长"),
    ("missing", "缺失"), ("tamper", "摘要"), ("broken", "分段校验"),
    ("packets", "编码包"),
])
def test_fallback_does_not_start_a_second_job(stage, monkeypatch, case, reason):  # noqa: F811
    from composition import interpolate

    base = render(_signed(stage))
    replace_last(stage, 1.5 if case == "timing" else 1.0)
    source = jobfiles.resolve_artifact(base["output_path"])
    if case == "disabled":
        monkeypatch.setattr(incremental, "COMPOSE_INCREMENTAL", False)
    if case == "missing":
        source.rename(source.with_suffix(".missing"))
    if case == "tamper":
        data = source.read_bytes()
        source.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    if case == "broken":
        def break_step(*args, **kwargs):
            raise interpolate.InterpolateUnavailable("模拟局部切分失败")

        monkeypatch.setattr(worker, "_run_postprocess", break_step)
    if case == "packets":
        original = incremental.probe

        def changed(path, *args):
            index = original(path, *args)
            if path.name == "joined.mp4":
                index.video[0] = "wrong"
            return index

        monkeypatch.setattr(incremental, "probe", changed)
    result = render(stage, width=720 if case == "resized" else 640)
    report = result["render"]
    assert report["mode"] == "full" and reason in report["reason"], report
    assert len(service.list_for_project(stage["project_id"])) == 2
    assert not list(jobfiles.job_dir(result["job_id"]).rglob("partial-*"))


def test_cancel_during_split_is_not_a_fallback(stage, monkeypatch):  # noqa: F811
    render(_signed(stage))
    replace_last(stage)

    def stop(*args, **kwargs):
        raise worker.Cancelled("模拟用户取消")

    monkeypatch.setattr(worker, "_run_postprocess", stop)
    queued = service.create(stage["project_id"], stage["episode_id"], stage["user_id"],
                            params={"width": 640, "height": 360, "fps": 24})
    assert worker.run_once(WID) == queued["job_id"]
    assert jobs.get(queued["job_id"])["status"] == "cancelled"
    assert not service.view(queued["id"])["artifact_url"]


@pytest.mark.parametrize("changes", [
    {"subtitles": [{"path": "x.srt"}]}, {"mode": "animatic"},
    {"shots": [{"transition": "crossfade"}]}, {"shots": [{"transition": "fade_black"}]},
])
def test_dependent_frames_require_full_render(changes):
    t = {"mode": "standard", "shots": [{"duration_ms": 1000, "video": {"media_kind": "video", "sha256": "x"}}]}
    p = {"width": 640, "height": 360, "fps": 24}
    assert incremental.profile(t, p, 640, 360, 24, None, True)
    assert not incremental.profile({**t, **changes}, p, 640, 360, 24, None, True)
    assert not incremental.profile(t, p, 640, 360, 24, {"to_fps": 24}, True)


def test_remix_never_inherits_the_old_audio(stage):  # noqa: F811
    import subprocess

    from composition import validators
    from config import FFMPEG_BIN
    from repositories.audio import clips

    _signed(stage)
    target = jobfiles.ensure_dirs(stage["jobs"][0]["id"])[1] / "speech.wav"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=700:duration=1",
                    str(target)], check=True)
    clip = clips.create(project_id=stage["project_id"], episode_id=stage["episode_id"],
                        shot_id=stage["shot_ids"][0], kind="dialogue", speaker="", text="音量",
                        created_by=stage["user_id"])
    clips.finish(clip["id"], status="ready", path=jobfiles.relative(target), duration_ms=1000)
    a = render(stage, audio_gains_db={"dialogue": 0})
    b = render(stage, audio_gains_db={"dialogue": -8})
    assert b["render"]["encoded"] == [] and b["render"]["audio"] == "mix"
    assert b["sha256"] != a["sha256"]
    assert validators.inspect(jobfiles.resolve_artifact(b["output_path"]))["has_audio"]
    replace_last(stage)
    c = render(stage, audio_gains_db={"dialogue": -8})
    assert c["render"]["encoded"] == [2] and c["render"]["audio"] == "copy"


def test_media_probe_cache_binds_content_and_stat(tmp_path, monkeypatch):
    from composition import validators

    target = tmp_path / "clip"
    target.write_bytes(b"first")
    calls = []

    def inspect(path):
        calls.append(path)
        return {"audio_codecs": ["aac"]}

    monkeypatch.setattr(validators, "inspect", inspect)
    validators.inspect_bound(target, "a")["audio_codecs"].clear()
    assert validators.inspect_bound(target, "a")["audio_codecs"] == ["aac"]
    assert len(calls) == 1
    validators.inspect_bound(target, "b")
    target.write_bytes(b"second")
    validators.inspect_bound(target, "b")
    assert len(calls) == 3


def test_unsafe_keyframe_or_clock_is_not_reused(tmp_path):
    from pathlib import Path

    from composition.packets import UnsafeCut, probe

    def execute(argv, _label):
        Path(argv[argv.index("-o") + 1]).write_text("".join(packets) +
            "stream|index=0|codec_name=h264|time_base=1/24|extradata_hash=header\n")
        return ""

    packets = [f"packet|stream_index=0|pts={n}|dts={n}|duration=1|flags=K__|data_hash=abc\n" for n in range(6)]
    source = tmp_path / "test.mp4"
    baseline = probe(source, [3, 3], 24, tmp_path, execute)
    assert len(baseline.video) == 2
    packets[3] = packets[3].replace("K__", "___")
    with pytest.raises(UnsafeCut, match="关键帧"):
        probe(source, [3, 3], 24, tmp_path, execute)
    packets[2] = packets[2].replace("dts=2", "dts=3")
    with pytest.raises(UnsafeCut, match="时钟"):
        probe(source, [3, 3], 24, tmp_path, execute)


def test_reuse_does_not_bypass_withdrawn_signature(stage):  # noqa: F811
    from repositories.reviews import reviews

    import services

    base = render(_signed(stage))
    replace_last(stage)
    queued = service.create(stage["project_id"], stage["episode_id"], stage["user_id"],
                            params={"width": 640, "height": 360, "fps": 24})
    old = stage["jobs"][0]
    reviews.upsert_sign(project_id=stage["project_id"], target_kind=reviews.JOB, target_id=old["id"],
                        gate_id=None, base_version=services.artifact_version(old), anchor="artifact",
                        decision="returned", note="收回原片", user_id=stage["user_id"])
    assert worker.run_once(WID) == queued["job_id"]
    assert service.view(queued["id"])["status"] == "failed"
    assert service.view(base["id"])["sha256"] == base["sha256"]


def test_incremental_copy_legacy_aac_tail(stage, monkeypatch):  # noqa: F811
    """原版短末包的 AAC 必须原样复用，不能因重封装改变时长而退回整片重算。"""
    import subprocess

    from composition import ffmpeg_runner
    from config import FFMPEG_BIN
    from repositories.audio import clips
    from test_segment_rework import _audio_packets

    _signed(stage)
    target = jobfiles.ensure_dirs(stage["jobs"][0]["id"])[1] / "legacy.wav"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=700:r=48000:d=2",
                    str(target)], check=True, timeout=8)
    clip = clips.create(project_id=stage["project_id"], episode_id=stage["episode_id"],
                        shot_id=stage["shot_ids"][0], kind="dialogue", speaker="", text="原轨",
                        created_by=stage["user_id"])
    clips.finish(clip["id"], status="ready", path=jobfiles.relative(target), duration_ms=2000)
    # 只在构造历史版本时模拟旧封装。新版本通过未替换的实际 Worker、分段和验收。
    original_args = ffmpeg_runner.audio_args

    def legacy_args(*args, **kwargs):
        inputs, maps, ducked = original_args(*args, **kwargs)
        maps.extend(["-bsf:a", r"side_data=remove=skip_samples,setts=duration=if(eq(NEXT_PTS\,NOPTS)\,768\,DURATION)"])
        return inputs, maps, ducked

    with monkeypatch.context() as setup:
        if b"side_data" in subprocess.check_output([FFMPEG_BIN, "-v", "error", "-bsfs"], timeout=8).split():
            setup.setattr(ffmpeg_runner, "audio_args", legacy_args)
        base = render(stage)
    before = _audio_packets(jobfiles.resolve_artifact(base["output_path"]))
    assert before["packets"][-1]["duration"] == 768
    replace_last(stage)
    current = render(stage)
    assert current["render"]["mode"] == "incremental", current["render"]
    assert current["render"]["audio"] == "copy" and current["render"]["encoded"] == [2]
    assert _audio_packets(jobfiles.resolve_artifact(current["output_path"])) == before
