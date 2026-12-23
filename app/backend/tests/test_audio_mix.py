"""音频中心的选用、试听、交接与复剪约束。"""
import io
import math
import shutil
import wave
from array import array

import pytest

from composition import audio_tracks, subtitles
from composition.versions import CutCopy
from config import FFMPEG_BIN, FFPROBE_BIN
from repositories.audio import clips
from repositories.content import assets, episodes, profiles, shots
from test_audio import _make_clip

requires_ffmpeg = pytest.mark.skipif(not (shutil.which(FFMPEG_BIN) and shutil.which(FFPROBE_BIN)),
                                     reason="需要 FFmpeg 工具链")


def sound(frequency=250, ms=500):
    data = io.BytesIO()
    with wave.open(data, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(array("h", (int(5000*math.sin(i*math.tau*frequency/16000))
                                       for i in range(ms * 16))).tobytes())
    return data.getvalue()


@pytest.fixture
def scene(fresh_project, as_role):
    client = as_role("editor")
    pid = fresh_project("editor")
    eid = episodes.create(pid, "悬桥")["id"]
    aid = assets.create(pid, "character", "掌灯人", "", "", [])["id"]
    profiles.upsert(aid, biography="守城人", personality="", growth_arc="", text_prompt="",
                    tts_voice="低沉", tts_mood="犹疑", tts_rate=0.85)
    shots.create(eid, "桥下", "", 1.5, [])
    sid = shots.create(eid, "掌灯人：「你迟了三年。」", "", 2, [aid])["id"]

    def put(kind="dialogue", frequency=250, text="你迟了三年。"):
        clip = _make_clip(client, pid, eid, sid, kind, text).json()
        response = client.post(f"/api/audio-clips/{clip['id']}/upload",
                               files={"file": ("clip.wav", sound(frequency), "audio/wav")})
        assert response.status_code == 200, response.text
        return response.json()

    return client, f"/api/projects/{pid}/episodes/{eid}/audio", pid, eid, sid, aid, put


def level(clip, enabled, *, delay=0, gain=0):
    return dict(clip_id=clip["id"], revision=clip["mix_revision"], enabled=enabled, offset_ms=delay, gain_db=gain)


def test_new_takes_are_kept_but_not_doubled(scene):
    c, url, pid, eid, sid, aid, put = scene
    a, b, other = put(), put(frequency=375), put(text="另一句")
    assert a["mix_enabled"] and not b["mix_enabled"] and other["mix_enabled"]
    assert c.post(f"/api/audio-clips/{b['id']}/lip-sync", json={}).status_code == 422
    data = c.get(url + "/desk").json()
    shot = data["shots"][1]
    assert shot["shot_id"] == sid and shot["roles"] == [aid]
    assert shot["line"] == {"speaker": "掌灯人", "text": a["text"]}
    assert next(v for v in data["voices"] if v["asset_id"] == aid)["tts_rate"] == .85
    assert all(t["role"] == aid for t in data["tracks"])
    r = c.patch(url+"/mix", json={"changes": [level(a, False), level(b, True, delay=250, gain=-6)]})
    assert r.status_code == 200 and r.json()[1]["mix_revision"] == 1
    assert not clips.get(a["id"])["mix_enabled"]
    assert clips.get(b["id"])["clip_gain_db"] == -6
    assert subtitles.build_srt_text(pid, eid).count(a["text"]) == 1


def test_mixing_conflict_rolls_back_entire_pair(scene):
    c, url, pid, eid, sid, aid, put = scene
    a, b = put(), put()
    change = level(a, False)
    assert c.patch(url+"/mix", json={"changes": [change]}).status_code == 200
    assert c.patch(url+"/mix", json={"changes": [level(b, True), change]}).status_code == 409
    assert not clips.get(b["id"])["mix_enabled"] and clips.get(b["id"])["mix_revision"] == 0
    assert c.patch(url+"/mix", json={"changes": [change, change]}).status_code == 422
    other = episodes.create(pid, "其他集")["id"]
    assert c.patch(url.replace(f"/{eid}/audio", f"/{other}/audio")+"/mix",
                   json={"changes": [level(b, True)]}).status_code == 409
    draft = _make_clip(c, pid, eid, sid).json()
    assert c.patch(url+"/mix", json={"changes": [level(draft, True)]}).status_code == 409


@pytest.mark.parametrize("k,value", [("gain_db", 13), ("gain_db", -61), ("offset_ms", -1),
                                     ("offset_ms", 0.2), ("enabled", "false"), ("revision", -1)])
def test_mix_limits(scene, k, value):
    c, url, *_, put = scene
    a = put()
    assert c.patch(url+"/mix", json={"changes": [{**level(a, True), k:value}]}).status_code == 422
    assert clips.get(a["id"])["mix_revision"] == 0


@requires_ffmpeg
def test_real_preview_matches_active_track_and_saved_delay(scene):
    c, url, pid, eid, sid, aid, put = scene
    a = put()
    put(frequency=440)
    old = c.get(url+"/desk").json()
    assert c.patch(url+"/mix", json={"changes":[level(a, True, delay=250, gain=-6)]}).status_code == 200
    assert c.post(url+"/audition", json={"revision":old["revision"]}).status_code == 422
    data = c.get(url+"/desk").json()
    assert data["total_ms"] == 3500 and not data["shots"][1]["measured"]
    assert next(t for t in data["tracks"] if t["enabled"])["start_ms"] == 1750
    response = c.post(url+"/audition", json={"start_ms":1500, "revision":data["revision"]})
    assert response.status_code == 200 and response.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(response.content)) as wav:
        assert wav.getframerate() == 48000 and wav.getnchannels() == 2
        samples = array("h", wav.readframes(wav.getnframes()))[::2]
    assert len(samples) == 96000 and max(samples[:11500]) == 0
    assert 1600 < max(samples[12500:34500]) < 2000 and max(samples[36500:]) == 0
    assert c.post(url+"/audition", json={"start_ms":3500, "revision":data["revision"]}).status_code == 422


@requires_ffmpeg
def test_recut_keeps_manual_effect_and_reanchors_it(scene):
    c, url, pid, eid, sid, aid, put = scene
    a, b = put("sfx"), put("music")
    assert c.patch(url+"/mix", json={"changes":[level(a,True,delay=225), level(b,True,delay=500)]}).status_code == 200
    tracks = [audio_tracks.track(clips.get(t["id"]), {sid:1000}, freeze=True) for t in (a,b)]
    assert [t["start_ms"] for t in tracks] == [1225,500]
    before = {"project_id":pid, "audio":[*tracks, {"kind":"sfx"}, {"kind":"original"}]}
    new = CutCopy(before, {}, True, False).audio({sid:2000})
    assert [t["start_ms"] for t in new] == [2225,500] and tracks[0]["start_ms"] == 1225
    assert c.post(f"/api/audio-clips/{a['id']}/lip-sync", json={}).status_code == 422


def test_playback_finds_actual_output_and_rejects_other_job(scene):
    from services.audio import audio_clip_view

    *_, put = scene
    row = dict(clips.get(put()["id"]), job_paths='["14/log.json","14/a.wav"]',
               path="14/a.wav", job_id=14)
    assert audio_clip_view(row)["artifact_index"] == 1
    row["path"] = "9/a.wav"
    assert audio_clip_view(row)["artifact_index"] is None
    with pytest.raises(ValueError, match="与所属作业不匹配"):
        audio_tracks.track(row, {}, freeze=False)
