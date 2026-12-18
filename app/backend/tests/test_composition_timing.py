"""剪点、连续叠化、字幕、工程与执行共用同一毫秒时间线。"""
import xml.etree.ElementTree as ET

import pytest

from composition import exporter, timing, validators
from composition.subtitles import build_srt_text
from repositories.content import shots
from test_shots import _episode


def clips():
    return [dict(shot_id=i, seq=i, start_ms=start, raw_duration_ms=2000, trim_in_ms=200,
                 trim_out_ms=200 + duration, duration_ms=duration, transition="crossfade", video={})
            for i, (start, duration) in enumerate([(0, 1400), (1100, 1200), (2100, 800), (2900, 300)], 1)]


def test_timing_is_shared_with_engineering_exports_and_subtitles(fresh_project):
    pid, eid = _episode(fresh_project)
    rows = clips()
    assert timing.layout(rows) == ({1: 0, 2: 1100, 3: 2100, 4: 2900}, 3200)
    for row in rows:
        shots.create(eid, f"画面 {row['seq']}", "", 2, [], trim_in_ms=200,
                     trim_out_ms=row["trim_out_ms"], transition=row["transition"])
    srt = build_srt_text(pid, eid)
    assert "00:00:02,100 --> 00:00:02,900" in srt and "00:00:02,900 --> 00:00:03,200" in srt
    draft = exporter._build_jianying_draft("EP", rows, [], "", 640, 360)
    assert draft["duration"] == 3_200_000
    assert [s["target_timerange"]["start"] for s in draft["tracks"][0]["segments"]] == [
        0, 1_100_000, 2_100_000, 2_900_000]
    assert draft["materials"]["videos"][0]["duration"] == 2_000_000
    assert draft["tracks"][0]["segments"][0]["source_timerange"] == {"start": 200000, "duration": 1400000}
    xml = ET.fromstring(exporter._build_fcpxml("EP", rows, [], 30, 640, 360))
    assert [tag.get("offset") for tag in xml.findall(".//asset-clip")] == ["0/30s", "33/30s", "63/30s", "87/30s"]
    assert xml.find(".//asset").get("duration") == "60/30s"


@pytest.mark.parametrize(("field", "value"), [
    ("trim_in_ms", -1), ("trim_out_ms", 2001), ("duration_ms", 1201), ("start_ms", 1300),
    ("shot_id", 1), ("transition", "bad"),
])
def test_bad_frozen_cut_cannot_reach_worker_or_export(field, value):
    rows = clips()
    rows[1][field] = value
    snapshot = dict(schema=validators.TIMELINE_SCHEMA, shots=rows, project_id=1, episode={"id": 1},
                    total_duration_ms=3200)
    for probe in (True, False):
        with pytest.raises(validators.MediaInvalid, match="第 2 镜.*重新发起合成"):
            validators.verify_inputs(snapshot, probe=probe)


def test_timing_preserves_legacy_starts_and_trim_semantics():
    rows = clips()
    for row in rows:
        del row["start_ms"]
    timing.check_snapshot(dict(shots=rows, total_duration_ms=3200))
    with pytest.raises(ValueError, match="总时长"):
        timing.check_snapshot(dict(shots=rows, total_duration_ms=3700))
    assert timing.trim_window(100, 0, 1000, strict=True) == (100, 1000)
    assert timing.trim_window(100, 5000, 1000, strict=False) == (100, 1000)
    assert timing.crossfade_overlap_ms(350, 320, "crossfade") == 80
    assert timing.crossfade_overlap_ms(350, 319, "crossfade") == 0
