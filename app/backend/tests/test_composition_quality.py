"""真实 FFmpeg 故障片、冻结工程、任务衔接与并发复核。"""
import subprocess

import pytest

from composition import quality, quality_scan, validators
from composition.quality_rules import Report
from config import FFMPEG_BIN
from repositories import composition_quality as reports
from repositories.compositions import compositions
from repositories.jobs import jobs
from tests.test_composition_binding import _render
from tests.test_m3_features import _has_ffmpeg, _make_approved_video
from tests.test_production import _episode, _shot, people_id
from tests.test_production_handoffs import board, sign

ffmpeg = pytest.mark.skipif(not _has_ffmpeg(), reason="需要真实 FFmpeg")


@pytest.fixture
def cut(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    sid = _shot(c, eid)["id"]
    source = _make_approved_video(pid, eid, sid, people_id(c), "black", seconds=2)
    res = c.post(f"/api/projects/{pid}/compositions",
                 json={"episode_id": eid, "fps": 24, "width": 640, "height": 360})
    assert res.status_code == 201, res.text
    comp = res.json()
    path = _render(comp)
    return c, pid, eid, comp, f"/api/compositions/{comp['id']}/quality", path, source


def _report(res):
    assert res.status_code == 200, res.text
    return res.json()["report"]


@ffmpeg
def test_质检按版本进入制作待办且复核不替代签字(cut, as_role):
    c, pid, eid, comp, url, path, _ = cut
    assert _report(c.get(url)) is None
    assert as_role("viewer").post(url).status_code == 403
    report = _report(c.post(url))
    assert _report(c.get(url)) == report
    assert report["errors"] == 0 and report["warnings"] >= 2
    assert report["metrics"]["decoded_frames"] >= 48
    assert {f["code"] for f in report["findings"]} >= {"black", "freeze"}
    assert all(f["shots"] == [1] and f["start_ms"] == 0 for f in report["findings"])
    assert next(s for s in report["sections"] if s["key"] == "sound")["status"] == "skipped"
    summary = c.get(f"/api/projects/{pid}/compositions").json()[0]["quality_summary"]
    assert summary == dict(errors=0, warnings=report["warnings"], checked_at=report["checked_at"], confirmed_at=None)
    assert as_role("outsider").get(url).status_code == as_role("outsider").post(url).status_code == 404
    items = board(c, pid, eid)["handoffs"]
    assert [i["kind"] for i in items] == ["quality", "sign"]
    assert items[0]["composition_id"] == comp["id"]
    data = dict(token=report["token"], reason="  ")
    assert c.post(url + "/confirm", json=data).status_code == 422
    data["reason"] = "转场留黑，剪辑已确认"
    assert as_role("viewer").post(url + "/confirm", json=data).status_code == 403
    confirmed = _report(c.post(url + "/confirm", json=data))
    assert confirmed["confirmed_at"] and confirmed["reason"] == data["reason"]
    assert c.get(f"/api/compositions/{comp['id']}").json()["quality_summary"]["confirmed_at"]
    assert c.post(url + "/confirm", json=data).status_code == 409
    assert [i["kind"] for i in board(c, pid, eid)["handoffs"]] == ["sign"]
    sign(c, pid, jobs.get(comp["job_id"]), "approved")
    new = _report(c.post(url))
    assert new["token"] != data["token"] and not new["confirmed_at"]
    assert c.post(url + "/confirm", json=data).status_code == 409
    assert [i["kind"] for i in board(c, pid, eid)["handoffs"]] == ["quality", "delivered"]
    next_cut = c.post(f"/api/projects/{pid}/compositions", json={"episode_id": eid}).json()
    assert next_cut["id"] != comp["id"]
    assert [i["kind"] for i in board(c, pid, eid)["handoffs"]] == ["composing"]
    assert _report(c.get(url)) == new


@ffmpeg
def test_同长换片不可读取旧结果或确认且不把错误文件交给解码器(cut, monkeypatch):
    c, _, _, comp, url, path, _ = cut
    report = _report(c.post(url))
    original = path.read_bytes()
    path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    monkeypatch.setattr(quality_scan, "scan", lambda *_: pytest.fail("不应解码被替换的文件"))
    assert c.get(url).status_code == c.post(url).status_code == 409
    assert c.post(url + "/confirm", json=dict(token=report["token"], reason="误报")).status_code == 409
    assert reports.latest(comp["id"])["token"] == report["token"]


@ffmpeg
def test_素材失效明确异常且禁止复核(cut):
    c, _, _, _, url, _, source = cut
    sign(c, source["project_id"], source, "returned")
    result = _report(c.post(url))
    assert result["errors"] == 1 and result["metrics"]["decoded"]
    assert result["findings"][0]["code"] == "sources"
    assert c.post(url + "/confirm", json=dict(token=result["token"], reason="确认")).status_code == 409


@ffmpeg
def test_并发重检或环境故障不覆盖后来的复核(cut, monkeypatch):
    c, _, _, comp, url, _, _ = cut
    report = _report(c.post(url))
    previous = reports.latest(comp["id"])
    assert quality._SLOT.acquire(False)
    try:
        assert c.post(url).status_code == 409
    finally:
        quality._SLOT.release()

    def timeout(*_):
        raise quality_scan.ScanUnavailable("超时")

    monkeypatch.setattr(quality_scan, "scan", timeout)
    assert c.post(url).status_code == 409
    _report(c.post(url + "/confirm", json=dict(token=report["token"], reason="已看")))
    assert reports.save(compositions.get(comp["id"]), people_id(c), "x", report, previous) is None
    assert _report(c.get(url))["confirmed_at"]


@ffmpeg
def test_实测静音和音画尾差且预演不报静帧(tmp_path):
    path = tmp_path / "quiet.mp4"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=320x240:d=3",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2.4", "-c:v", "libx264",
                    "-c:a", "aac", str(path)], check=True)
    info = validators.inspect(path, demuxer="mov", timings=True)
    scan = quality_scan.scan(path, info)
    report = Report()
    report.media({"total_duration_ms": 3000, "mode": "animatic"}, {}, info, scan)
    assert {f["code"] for f in report.findings} == {"silence", "quiet", "av"}
    assert report.metrics["av_end_ms"] == pytest.approx(-600, abs=30)
    assert scan["decoded_frames"] == 75


def test_字幕越界重叠排版和形态变化定位到叠化两镜():
    report = Report()
    shots = [{"seq": seq, "duration_ms": 2000, "transition": "crossfade",
              "continuity_assets": [{"id": 5100, "variants": [{"id": seq}]}]} for seq in (6, 7)]
    report.cuts({"shots": shots})
    report.subtitles({"draft_srt": "1\n00:00:01,800 --> 00:00:02,000\n" + "宽"*22 +
                      "\n\n2\n00:00:01,900 --> 00:00:04,000\n字幕\n\n3\n坏时间\n字幕"}, 3700)
    findings = {f["code"]: f for f in report.findings}
    assert set(findings) == {"variant", "overflow", "overlap", "invalid", "layout"}
    assert all(findings[k]["shots"] == [6, 7] for k in ("variant", "layout", "overlap"))
    assert "5100" not in str(report.export())


def test_检测失败缺失音轨及过多异常均不静默通过():
    info = dict(width=320, height=240, duration_ms=2000, has_audio=False, frames=60)
    r = Report()
    r.media({"total_duration_ms": 1000, "audio": [{}]}, {}, info, dict(decoded=True, decoded_frames=50, events=[]))
    assert r.errors == 3
    for _ in range(201):
        r.add("sound", "peak", "电平", "试听")
    assert len(r.findings) == 200 and r.export()["truncated"] and r.warnings == 201
    r = Report()
    r.media({"total_duration_ms": 2000}, {}, info, dict(decoded=False))
    assert r.errors and r.sections["picture"]["status"] == "skipped"


@ffmpeg
def test_扫描中换片不发布结论(cut, monkeypatch):
    c, _, _, comp, url, path, _ = cut
    real = quality_scan.scan

    def replace(*args):
        result = real(*args)
        path.write_bytes(b"changed")
        return result

    monkeypatch.setattr(quality_scan, "scan", replace)
    assert c.post(url).status_code == 409
    assert reports.latest(comp["id"]) is None


def test_声画起始偏差满幅提示与小范围帧长误差():
    r = Report()
    info = dict(width=640, height=360, duration_ms=2100, has_audio=True, video_duration_ms=2100,
                audio_start_time_ms=140, audio_duration_ms=1960, video_start_time_ms=0)
    r.media({"total_duration_ms": 2000}, {}, info,
            dict(decoded=True, decoded_frames=50, events=[], mean_db=-15, max_db=-0.1))
    assert {f["code"] for f in r.findings} == {"peak", "av"}
    assert r.metrics["av_start_ms"] == 140 and not r.metrics["av_end_ms"]
    assert not r.errors


@ffmpeg
def test_改动冻结快照不能沿用报告且不同项目来源不可检查(cut):
    from db import get_conn

    c, _, _, comp, url, _, _ = cut
    old = _report(c.post(url))
    with get_conn() as conn:
        conn.execute("UPDATE composition SET timeline_json=json_set(timeline_json,'$.project_id',-1) WHERE id=?",
                     (comp["id"],))
    assert c.get(url).status_code == c.post(url).status_code == 409
    assert c.post(url + "/confirm", json=dict(token=old["token"], reason="复核")).status_code == 409
    assert reports.latest(comp["id"])["token"] == old["token"]
