"""真实 AAC、剪点及工程导出。"""
import array
import copy
import json
import subprocess
from zipfile import ZipFile

import pytest

import jobfiles
import worker
from composition import service, validators
from composition.exporter import build_export_bundle_zip
from composition.timing import original_clips
from config import FFMPEG_BIN
from repositories.content import episodes, shots
from repositories.jobs import jobs
from test_composition import _approve, _has_ffmpeg
from test_shot_media import _upload


def test_original_audio_selection_and_crossfade():
    video = dict(path="a", bytes=50, sha256="a"*64, has_audio=True)
    timeline = dict(shots=[dict(shot_id=i, seq=i, video=video, duration_ms=2000, trim_in_ms=100,
                                transition="crossfade") for i in (1, 2, 3)],
                    audio=[dict(kind="dialogue", shot_id=1), dict(kind="narration", shot_id=2)])
    assert not original_clips(timeline)
    timeline["source_audio"] = "auto"
    a, b = original_clips(timeline)
    assert (a["shot_id"], a["start_ms"], a["trim_in_ms"]) == (2, 1700, 100)
    assert (a["fade_in_ms"], a["fade_out_ms"], b["start_ms"], b["fade_out_ms"]) == (300, 300, 3400, 0)
    timeline["source_audio"] = "mix"
    assert len(original_clips(timeline)) == 3
    timeline["source_audio"] = "off"
    assert not original_clips(timeline)


@pytest.mark.skipif(not _has_ffmpeg(), reason="requires ffmpeg")
def test_original_audio_follows_selected_trim_and_gain(fresh_project, people, as_role, tmp_path, clean_queue):
    pid, uid = fresh_project("editor"), people["editor"]["id"]
    eid = episodes.create(pid, "有声样片")["id"]
    sid = shots.create(eid, "截取后半段", "", 2, [], trim_in_ms=1000, trim_out_ms=1750)["id"]
    src = tmp_path / "clip.mp4"
    # 首秒静音，后半段正弦。若丢失入点，成片会整段静音。
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:d=2:r=24",
                    "-f", "lavfi", "-i", "sine=f=660:r=48000:d=1", "-af", "adelay=1000",
                    "-c:v", "libx264", "-c:a", "aac", "-pix_fmt", "yuv420p", str(src)], check=True)
    r = _upload(as_role("editor"), sid, src.read_bytes())
    assert r.status_code == 201, r.text
    _approve(jobs.get(r.json()["job_id"]), pid, uid)
    peaks = []
    for mode, gain in [("auto", 0), ("mix", -6), ("off", 0)]:
        item = service.create(pid, eid, uid, params={"source_audio": mode, "audio_gains_db": {"original": gain}})
        assert worker.run_once("original-audio") == item["job_id"]
        completed = service.view(item["id"])
        assert completed["status"] == "succeeded", completed.get("error_message")
        path = jobfiles.resolve_artifact(completed["output_path"])
        info = validators.inspect(path)
        assert abs(info["duration_ms"] - 750) < 50 and info["has_audio"] == (mode != "off")
        if mode == "off":
            assert not completed["audio"]
            continue
        pcm = subprocess.check_output([FFMPEG_BIN, "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-"])
        peaks.append(max(array.array("h", pcm)))
        bad = copy.deepcopy(completed["timeline"])
        bad["audio"][0]["trim_in_ms"] = 0
        with pytest.raises(validators.MediaInvalid, match="原声"):
            validators.verify_inputs(bad)
        dest = tmp_path / "cut.zip"
        build_export_bundle_zip(item["id"], dest)
        with ZipFile(dest) as archive:
            draft = json.loads(archive.read("draft_content.json"))
            assert len([k for k in archive.namelist() if k.endswith(".mp4")]) == 1
            assert draft["tracks"][0]["segments"][0]["volume"] == 0
            audio = draft["tracks"][1]["segments"][0]
            assert audio["source_timerange"] == {"start": 1000000, "duration": 750000}
            assert audio["volume"] == pytest.approx(10 ** (gain / 20))
    assert peaks[0] > 1000 and 0.4 < peaks[1] / peaks[0] < 0.6
