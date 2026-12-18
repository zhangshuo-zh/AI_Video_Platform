"""按台词生成和下载独立字幕，无需本机安装 FFmpeg。"""
import pytest

import jobfiles
from composition import subtitles
from repositories.audio import clips
from repositories.content import episodes, shots
from repositories.projects import projects


@pytest.fixture
def story(fresh_project, monkeypatch):
    monkeypatch.setattr(subtitles.validators, "subtitle_filter_available", lambda: False)
    pid = fresh_project("editor")
    eid = episodes.create(pid, "雨夜")["id"]
    shots.create(eid, "空镜开场", "", 4, [], trim_in_ms=500, trim_out_ms=2500)
    sid = shots.create(eid, "主角走到桥头", "", 3, [])["id"]
    shots.create(eid, "空镜收尾", "", 1, [])
    return pid, eid, sid


def line(story, kind, text):
    pid, eid, sid = story
    clips.create(project_id=pid, episode_id=eid, shot_id=sid, kind=kind,
                 speaker="", text=text, created_by=None)


def test_dialogue_only_preserves_timing_and_registration_order(story, as_role):
    pid, eid, _ = story
    line(story, "dialogue", "你来了。")
    line(story, "narration", "风停了。\r\n\r\n雨还在下。")
    line(story, "dialogue", "我到了。")
    line(story, "music", "不应显示的配乐说明")
    expected = "1\n00:00:02,000 --> 00:00:05,000\n你来了。\n风停了。\n雨还在下。\n我到了。\n"
    assert subtitles.build_srt_text(pid, eid, fill_missing=None) == expected
    url = f"/api/projects/{pid}/episodes/{eid}/composition-subtitles/auto"
    c = as_role("editor")
    out = c.post(url, params={"fill_missing": "false"})
    assert out.status_code == 201 and not out.json()["subtitle_supported"]
    path = out.json()["generated_path"]
    response = c.get(f"/api/projects/{pid}/composition-subtitles/download", params={"path": path})
    assert response.status_code == 200 and response.content.decode() == expected
    assert response.headers["content-type"] == "application/x-subrip"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["content-disposition"].endswith('.srt"')
    assert "no-store" in response.headers["cache-control"]
    snapshot = subtitles.snapshot(jobfiles.resolve_subtitle(pid, path), path)
    assert len(snapshot["cues"]) == 1 and snapshot["cues"][0]["text"].splitlines()[-1] == "我到了。"
    legacy = c.post(url).json()["generated_path"]
    text = jobfiles.resolve_subtitle(pid, legacy).read_text()
    assert "空镜开场" in text and "空镜收尾" in text and "主角走到桥头" not in text


def test_silent_story_only_uses_descriptions_if_enabled(story, as_role):
    pid, eid, _ = story
    line(story, "dialogue", "  ")
    url = f"/api/projects/{pid}/episodes/{eid}/composition-subtitles/auto"
    c = as_role("editor")
    response = c.post(url, params={"fill_missing": False})
    assert response.status_code == 422 and "补分镜描述" in response.json()["detail"]
    assert jobfiles.list_subtitles(pid) == []
    out = c.post(url, params={"fill_missing": True})
    assert out.status_code == 201
    text = jobfiles.resolve_subtitle(pid, out.json()["generated_path"]).read_text()
    assert "主角走到桥头" in text and text == subtitles.build_srt_text(pid, eid, fill_missing=None)


def test_subtitle_download_rechecks_project_access_and_content(story, fresh_project, as_role, people):
    pid, _, _ = story
    projects.add_member(pid, people["viewer"]["id"], people["editor"]["id"])
    data = b"WEBVTT\n\n00:01.000 --> 00:02.000\nhello\n"
    path = jobfiles.save_subtitle(pid, data, ".vtt")
    url = f"/api/projects/{pid}/composition-subtitles/download"
    viewer = as_role("viewer")
    response = viewer.get(url, params={"path": path})
    assert response.status_code == 200 and response.content == data
    assert response.headers["content-type"].startswith("text/vtt")
    assert as_role("outsider").get(url, params={"path": path}).status_code == 404
    other = jobfiles.save_subtitle(fresh_project("editor"), data, ".vtt")
    assert viewer.get(url, params={"path": other}).status_code == 404
    target = jobfiles.resolve_subtitle(pid, path)
    target.write_bytes(b"damaged")
    assert viewer.get(url, params={"path": path}).status_code == 422
    target.unlink()
    assert viewer.get(url, params={"path": path}).status_code == 404


def test_generated_files_follow_upload_limits(story, monkeypatch):
    pid, eid, _ = story
    monkeypatch.setattr(subtitles, "MAX_SUBTITLE_BYTES", 20)
    with pytest.raises(subtitles.SubtitleInvalid, match="超过"):
        subtitles.generate_srt_from_shots(pid, eid)
    assert jobfiles.list_subtitles(pid) == []
