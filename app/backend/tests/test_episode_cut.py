"""本集选片从 A/B 到实际输出，与试拍、产线、历史快照相互隔离。"""
import json
from zipfile import ZipFile

import pytest

import jobfiles
import precheck
import production
import services
from composition import exporter, service, subtitles, timeline
from db import get_conn
from repositories.audio import clips
from repositories.compositions import compositions
from repositories.content import episodes, shots
from repositories.jobs import jobs
from services.artifact_state import load_artifact_states
from services.media_selection import shot_input
from test_composition import _approve, _clip, _has_ffmpeg
from test_composition_binding import _decide, _multivideo, _render, _rgb
from test_m3_features import _write_test_wav
from test_segment_rework import _ffmpeg
from test_shots import _episode

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


@pytest.fixture
def shot(fresh_project, as_role, clean_queue):
    pid, eid = _episode(fresh_project)
    sid = shots.create(eid, "雨夜", "", 1, [])["id"]
    return pid, eid, sid, as_role.id("editor")


def _pick(job):
    state = load_artifact_states([job])[job["id"]]
    return {"job_id": job["id"], "artifact_version": state.version, "artifact_index": state.media_index,
            "review_id": state.binding["review_id"]}


def _save(c, sid, job, **opts):
    return c.put(f"/api/shots/{sid}/cut", json={
        "expected_revision": shots.get(sid)["revision"], "selection": _pick(job) if job else None, **opts})


def test_mixed_resolutions_do_not_restart_soundtrack_at_cuts(shot):
    """核对解码后的采样长度。时间戳回退时 MP4 的标称时长仍然正确。"""
    pid, eid, sid, uid = shot
    for index, color in enumerate(("red", "green", "blue")):
        if index:
            sid = shots.create(eid, color, "", 1, [])["id"]
        job = _clip(pid, eid, sid, uid, color)
        _, outputs = jobfiles.ensure_dirs(job["id"])
        if index == 1:
            _ffmpeg("-y", "-f", "lavfi", "-i", "color=c=green:s=800x448:d=1:r=24", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(outputs / f"{job['id']}-{color}.mp4"))
        _approve(job, pid, uid)
    music = _write_test_wav(outputs / "music.wav", seconds=4)
    clip = clips.create(project_id=pid, episode_id=eid, shot_id=None, kind="music", speaker="", text="", created_by=uid)
    clips.finish(clip["id"], status="ready", path=jobfiles.relative(music), duration_ms=4000)
    comp = service.create(pid, eid, uid, params={"fps": 24, "audio_gains_db": {"music": -7}})
    path = _render(comp)
    pcm = _ffmpeg("-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "s16le", "-")
    assert abs(len(pcm) // 2 - comp["total_duration_ms"] * 48) <= 1024


def test_adopted_file_survives_trials_and_render_uses_real_trim(shot, as_role, tmp_path):
    pid, eid, sid, uid = shot
    c = as_role("editor")
    job, red, blue = _multivideo(shot)
    _decide(job, uid, anchor="artifact:1")
    original = services.shot_source_version(shots.get(sid))
    response = _save(c, sid, job, trim_in_ms=100, trim_out_ms=800)
    assert response.status_code == 200, response.text
    assert response.json()["adopted"]["artifact_index"] == 1
    trial = _clip(*shot, "yellow", 2)
    assert jobs.latest_succeeded_videos_by_shot(eid)[sid]["id"] == trial["id"]
    assert services.shot_source_version(shots.get(sid)) == original
    assert shot_input(pid, shots.get(sid)) == ("video", jobfiles.relative(blue))
    view = production.shot_workbench(sid)
    assert view["compose_ready"]["can_compose"] and view["compose_ready"]["job_id"] == job["id"]
    assert view["review"]["pending"][0]["job_id"] == trial["id"]
    row, = c.get(f"/api/episodes/{eid}/shots?include_jobs=true").json()
    assert row["job_summary"]["latest"]["id"] == trial["id"]
    assert row["job_summary"]["preview"] == {
        "job_id": job["id"], "index": 1, "capability": "video",
        "artifact_version": load_artifact_states([job])[job["id"]].version,
    }
    assert "00:00:00,700" in subtitles.build_srt_text(pid, eid)
    assert not precheck.composition_precheck(pid, eid)["blocking"]
    _approve(trial, pid, uid)
    assert timeline.build(pid, eid, shot_jobs={sid: trial["id"]})["shots"][0]["video"]["job_id"] == trial["id"]
    comp = service.create(pid, eid, uid)
    assert comp["total_duration_ms"] == 700
    assert _save(c, sid, None).status_code == 200
    assert timeline.build(pid, eid)["shots"][0]["video"]["job_id"] == trial["id"]
    assert _rgb(_render(comp)) == _rgb(blue) != _rgb(red)
    dest = tmp_path / "copy.zip"
    exporter.build_export_bundle_zip(comp["id"], dest)
    with ZipFile(dest) as archive:
        draft = json.loads(archive.read(next(k for k in archive.namelist() if k.endswith("draft_content.json"))))
        assert draft["tracks"][0]["segments"][0]["source_timerange"] == {"start": 100000, "duration": 700000}


@pytest.mark.parametrize("problem", ["revoked", "switched", "deleted", "missing", "changed", "source"])
def test_invalid_adoption_never_uses_next_video(shot, as_role, problem):
    pid, eid, sid, uid = shot
    c = as_role("editor")
    job, red, blue = _multivideo(shot)
    _decide(job, uid, anchor="artifact:1")
    if problem == "source":
        with get_conn() as conn:
            conn.execute("UPDATE job SET source_version=? WHERE id=?",
                         (services.shot_source_version(shots.get(sid)), job["id"]))
    assert _save(c, sid, job).status_code == 200
    replacement = _clip(*shot, "green")
    _approve(replacement, pid, uid)
    if problem == "missing":
        blue.unlink()
    elif problem == "changed":
        blue.write_bytes(red.read_bytes().ljust(blue.stat().st_size, b"\0"))
    elif problem == "deleted":
        with get_conn() as conn:
            conn.execute("DELETE FROM job WHERE id=?", (job["id"],))
    elif problem == "source":
        with get_conn() as conn:
            conn.execute("UPDATE shot SET prompt='changed' WHERE id=?", (sid,))
    else:
        _decide(job, uid, "returned", "artifact:1")
        if problem == "switched":
            _decide(job, uid, anchor="artifact:0")
    for mode in ("standard", "animatic"):
        with pytest.raises(timeline.CompositionInvalid) as err:
            timeline.build(pid, eid, mode=mode)
        assert "第 1 镜" in str(err.value.reasons)
    assert not production.shot_workbench(sid)["compose_ready"]["can_compose"]
    assert shot_input(pid, shots.get(sid)) == ("", "")
    if problem == "revoked":
        import diskplan

        assert not diskplan.gc_execute(project_id=pid, job_ids=[job["id"]])["deleted_jobs"]
        assert blue.exists() and red.exists()
    assert _save(c, sid, None).status_code == 200
    if problem == "revoked":
        assert job["id"] not in jobs.gc_reference_snapshot(pid)["protected_ids"]
    assert timeline.build(pid, eid)["shots"][0]["video"]["job_id"] == replacement["id"]


def test_adopt_guards_and_preparation_fence(shot, as_role):
    pid, eid, sid, uid = shot
    c = as_role("editor")
    job = _clip(*shot, "blue")
    other = shots.create(eid, "下一镜", "", 1, [])["id"]
    _approve(_clip(pid, eid, other, uid, "red"), pid, uid)
    fake = {"job_id": job["id"], "artifact_version": "old", "artifact_index": 0, "review_id": 1}
    assert _save(c, sid, None, selection=fake).status_code == 422
    _approve(job, pid, uid)
    assert _save(c, other, job).status_code == 422
    assert _save(c, sid, job, expected_revision=99).status_code == 409
    assert _save(c, sid, None, selection={**_pick(job), "artifact_index": 1}).status_code == 409
    assert _save(c, sid, job, trim_in_ms=100, trim_out_ms=199).status_code == 422
    assert _save(c, sid, job, trim_out_ms=9000).status_code == 422
    prepared = service.prepare_composition(pid, eid)
    assert _save(c, sid, job, transition="crossfade").status_code == 200
    assert c.patch(f"/api/shots/{sid}", json={"expected_revision": shots.get(sid)["revision"],
                                             "trim_out_ms": 9000}).status_code == 422
    with pytest.raises(service.CompositionConflict):
        service.publish_composition(prepared, uid, None, None)
    assert not compositions.list_for_project(pid)


def test_signed_copy_uses_only_chosen_changes_and_preserves_mix(shot, as_role):
    pid, eid, sid, uid = shot
    c = as_role("editor")
    second = shots.create(eid, "交接", "", 1, [])["id"]
    a = _clip(*shot, "blue")
    b = _clip(pid, eid, second, uid, "red")
    for job in [a, b]:
        _approve(job, pid, uid)
    _, outputs = jobfiles.ensure_dirs(a["id"])
    voice = _write_test_wav(outputs / "voice.wav", freq=440)
    clip = clips.create(project_id=pid, episode_id=eid, shot_id=second,
                        kind="dialogue", speaker="甲", text="等一下。", created_by=uid)
    clips.finish(clip["id"], status="ready", path=jobfiles.relative(voice), duration_ms=1000)
    origin = service.create(pid, eid, uid, params={"fps": 25, "bgm_ducking": False,
                            "audio_gains_db": {"dialogue": -4, "music": -7}})
    _render(origin)
    url = f"/api/compositions/{origin['id']}/compare"
    create = f"/api/projects/{pid}/compositions"
    draft = {"episode_id": eid, "cut_copy": {"base_id": origin["id"], "working_shot_ids": [sid]}}
    assert c.post(create, json=draft).status_code == 422
    _approve(jobs.get(origin["job_id"]), pid, uid)
    assert _save(c, sid, a, trim_in_ms=300).status_code == 200
    result = c.post(url, json={}).json()
    assert result["signed"] and result["duration_delta_ms"] == -300
    assert result["cuts"] == [[1, 2]] and result["shots"][0]["reasons"] == ["剪点"]
    assert result["subtitles_changed"] and result["audio_changed"]
    _clip(pid, eid, second, uid, "yellow")
    assert c.post(url, json={}).json()["blocking"]
    preview = c.post(url, json={"draft": draft}).json()
    assert not preview["blocking"] and not preview["mix_changed"] and not preview["subtitles_changed"]
    assert len(compositions.list_for_project(pid)) == 1
    draft["cut_copy"]["expected_digest"] = "0" * 64
    assert c.post(create, json=draft).status_code == 409
    draft["cut_copy"]["expected_digest"] = preview["digest"]
    response = c.post(create, json=draft)
    assert response.status_code == 201, response.text
    new = response.json()
    assert new["params"]["fps"] == 25 and not new["params"]["bgm_ducking"]
    assert new["audio"][0]["gain_db"] == -4
    assert new["audio"][0]["start_ms"] == origin["audio"][0]["start_ms"] - 300
    assert new["timeline"]["shots"][1]["video"] == origin["timeline"]["shots"][1]["video"]
    assert shots.get(second)["adopted_video_json"] is None
    assert service.view(origin["id"])["timeline"] == origin["timeline"]
    _render(new)
    assert c.post(url, json={"other_id": new["id"]}).json()["duration_delta_ms"] == -300
    draft["episode_id"] = episodes.create(pid, "别集")["id"]
    assert c.post(create, json=draft).status_code == 422
    draft["episode_id"] = eid
    _write_test_wav(voice, freq=660)
    assert "原版音频" in c.post(create, json=draft).text
    _decide(jobs.get(origin["job_id"]), uid, "returned")
    assert "签字" in c.post(create, json=draft).text


def test_copy_revalidates_foley_and_keeps_the_original_revision(shot, as_role):
    from test_foley_recipe import _coast, _put

    pid, eid, sid, uid = shot
    c = as_role("editor")
    job, _, _ = _multivideo(shot)
    _decide(job, uid, anchor="artifact:1")
    recipe = _coast()
    recipe["duration"] = 1
    revision = _put(c, f"/api/projects/{pid}/foley", recipe).json()["revision"]
    original = service.create(pid, eid, uid, params={"foley_revision": revision})
    _render(original)
    _approve(jobs.get(original["job_id"]), pid, uid)
    draft = {"episode_id": eid, "cut_copy": {"base_id": original["id"]}}
    url = f"/api/projects/{pid}/compositions"
    assert _save(c, sid, job, trim_in_ms=300).status_code == 200
    clone = c.post(url, json=draft).json()
    assert clone["timeline"]["foley"] == original["timeline"]["foley"]
    assert clone["timeline"]["shots"][0]["trim_in_ms"] == 0
    assert clone["audio"] == original["audio"]
    draft["cut_copy"]["working_shot_ids"] = [sid]
    assert "拟音与正式成片时间线时长不一致" in c.post(url, json=draft).text
    no_fx = c.post(url, json={**draft, "foley_revision": None}).json()
    assert "foley" not in no_fx["timeline"] and no_fx["total_duration_ms"] == 700


def test_copy_cross_episode_order_and_signature_protection(shot, as_role):
    pid, eid, sid, uid = shot
    c = as_role("editor")
    job = _clip(*shot, "blue")
    _approve(job, pid, uid)
    comp = service.create(pid, eid, uid)
    _render(comp)
    _approve(jobs.get(comp["job_id"]), pid, uid)
    endpoint = f"/api/compositions/{comp['id']}/compare"
    draft = {"episode_id": eid, "cut_copy": {"base_id": comp["id"]}}
    other = episodes.create(pid, "别集")["id"]
    assert c.post(endpoint, json={"draft": {**draft, "episode_id": other}}).status_code == 422
    assert c.post(endpoint, json={"other_id": comp["id"] + 99999}).status_code == 404
    _decide(job, uid, "returned")
    _clip(*shot, "red")
    assert job["id"] in jobs.gc_reference_snapshot(pid)["protected_ids"]
    assert c.post(endpoint, json={"draft": draft}).json()["blocking"]
    _approve(job, pid, uid)
    shots.create(eid, "新增", "", 2, [])
    assert "镜头已增删" in c.post(endpoint, json={"draft": draft}).text
