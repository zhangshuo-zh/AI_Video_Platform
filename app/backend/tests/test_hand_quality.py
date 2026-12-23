"""Mechanics and permission checks need neither a network nor model weights."""

from io import BytesIO
import json

import pytest
from PIL import Image
from composition import hand_quality as qc
from repositories import hand_samples


@pytest.fixture
def vision():
    pytest.importorskip("cv2")
    from prop_motion import anatomy as logic

    return logic


def test_side_switch_requires_repeated_evidence_and_respects_cuts(vision):
    def track(hand, arm="Right", x=100):
        return [
            dict(
                hand=hand,
                arm=arm,
                mirror=True,
                head=[x, 50],
                end=[300, 80],
                guard=[x, 80],
                radius=40,
                issues=[],
            )
        ]

    for cuts, expected in [([0], 1), ([0, 3], 0)]:
        rows = [track(side) for side in ["Right"] * 3 + ["Left"] * 3]
        vision.attach(rows, cuts)
        assert vision.summary(rows)["switch"] == expected
    for stream in [
        [track("Right") for _ in range(3)] + [track("Left")] + [track("Right") for _ in range(3)],
        [track("Right") for _ in range(3)] + [[]] + [track("Left") for _ in range(3)],
        [track("Right") for _ in range(3)] + [track("Left", x=400) for _ in range(3)],
        [track("Right") for _ in range(3)] + [track("Right", arm="Left") for _ in range(3)],
    ]:
        vision.attach(stream, [0])
        assert vision.summary(stream)["switch"] == 0


def test_overlapping_actors_not_one_track(vision):
    def point(x, label):
        return dict(
            hand=label,
            mirror=True,
            head=[x, 12],
            guard=[x, 80],
            end=[200, 180],
            radius=40,
            issues=[],
        )

    rows = [[point(100, "Left"), point(122, "Right")] for _ in range(6)]
    vision.attach(rows, [0])
    assert len({r["track"] for g in rows for r in g}) == 12


def test_wrist_angle_requires_reliable_projected_forearm(vision):
    import numpy as np

    h = np.array([[110.0, 60.0]] * 21)
    h[0] = [130, 60]
    arm = np.array([[80.0, 10.0, 1], [80, 60, 1], [130, 60, 1]])
    hit = dict(guard=[155, 60], end=[222, 60], width=12)
    assert "wrist" in vision.inspect_hand(h, arm, hit)[0]
    arm[1, 2] = 0.2
    assert vision.inspect_hand(h, arm, hit)[1]["angle"] is None


def test_grip_requires_open_or_detached_fingers(vision):
    import numpy as np

    hand = np.array([[120.0, 100.0]] * 21)
    arm = np.array([[10.0, 50.0, 1], [70, 100, 1], [120, 100, 1]])
    for i, n in enumerate((5, 9, 13, 17)):
        for t in range(4):
            hand[n + t] = [120 + (i - 1.5) * (7 + 5 * t), 90 - t * 8]
    hit = dict(guard=[120.0, 70.0], end=[120, 5], width=8)
    assert "grip" in vision.inspect_hand(hand, arm, hit)[0]
    hand[:] = [120, 90]
    assert "grip" not in vision.inspect_hand(hand, arm, hit)[0]


def test_crop_is_evidence_only(vision):
    from prop_motion import anatomy_preview
    import numpy as np

    data = np.zeros((320, 320, 3), np.uint8)
    with pytest.raises(ValueError, match="细节"):
        anatomy_preview.locate(data, data[:48, :48])


def test_unsafe_transfer_stays_original(vision):
    from prop_motion import anatomy_repair as r
    import numpy as np

    raw = np.zeros((512, 768, 3), np.uint8)
    fault = dict(
        head=[500, 150],
        arm="Right",
        hand="Left",
        mirror=True,
        center=[450, 300],
        guard=[400, 270],
        end=[250, 85],
        width=15,
        radius=40,
        margin=0.8,
        issues=["reversal"],
    )
    ok = dict(fault, hand="Right", issues=[])
    for other in [
        dict(ok, mirror=False),
        dict(ok, head=[310, 150]),
        dict(ok, arm="Left"),
        dict(ok, issues=["wrist"]),
    ]:
        assert not r.matches(fault, other)
    assert r.propose(None, raw, [fault], [(raw.copy(), [ok], 5)]) is None
    assert r.propose(None, raw, [fault], [(np.full_like(raw, 255), [ok], 5)]) is None
    assert not raw.any()


def _png(size=(300, 320)):
    buf = BytesIO()
    Image.new("RGB", size, "gray").save(buf, "PNG")
    return buf.getvalue()


def _report():
    return dict(
        engine="hand-qc-1",
        rows=[[]],
        cuts=[0],
        size=[300, 320],
        unknown=1,
        counts=dict(reversal=0, wrist=0, grip=0, switch=0),
        repairs={},
    )


def test_result_rejects_false_clear_and_unverifiable_repair(tmp_path):
    raw = _report()
    for change in [
        dict(unknown=0),
        dict(cuts=[1]),
        dict(counts={}),
        dict(repairs={"0": {}}),
        dict(size=[320, 300]),
    ]:
        (tmp_path / "quality.json").write_text(json.dumps(raw | change))
        with pytest.raises(ValueError, match="回执"):
            qc._verified(tmp_path, (300, 320), 1)
    with pytest.raises(ValueError, match="范围"):
        qc._verify_mask(_png(), _png(), dict(box=[2, 3, 150, 170], pixels=2))


def test_sample_access_duplicate_and_independent_counts(as_role, fresh_project, monkeypatch):
    project = fresh_project()
    other = fresh_project()
    route = f"/api/projects/{project}/quality/hand-samples"

    def fake(folder, steps):
        assert steps == [("anatomy_preview", [])]
        (folder / "quality.json").write_text(json.dumps(_report()))

    monkeypatch.setattr(qc.joint_runtime, "installed", lambda: True)
    monkeypatch.setattr(qc.landmark_runtime, "run", fake)
    form = dict(
        data={"title": "蓝衣剑客 · 握剑疑点"}, files={"file": ("image.png", _png(), "image/png")}
    )
    with as_role("admin") as client:
        count = client.get(route.replace("hand-samples", "samples")).json()["count"]
        result = client.post(route, **form)
        assert result.status_code == 200, result.text
        key = result.json()["id"]
        source = f"{route}/{key}/source"
        assert client.get(source).content == _png()
        assert "no-store" in client.get(source).headers["cache-control"]
        assert client.get(f"{route}/{key}/proposal").status_code == 404
        assert (
            client.get(source.replace(f"/projects/{project}/", f"/projects/{other}/")).status_code
            == 404
        )
        assert client.post(route, **form).status_code == 422
        assert client.get(route).json()["items"][0]["report"]["unknown"] == 1
        assert client.get(route.replace("hand-samples", "samples")).json()["count"] == count
        assert not hand_samples.remove(other, key)
        assert client.delete(f"{route}/{key}").status_code == 200
        assert client.get(source).status_code == 404
    with as_role("viewer") as viewer:
        assert viewer.post(route, **form).status_code == 403
        assert viewer.delete(f"{route}/{key}").status_code == 403


def test_image_limits_and_busy_slot(monkeypatch):
    monkeypatch.setattr(qc.joint_runtime, "installed", lambda: True)
    assert qc._image(_png((248, 172)), True) == (248, 172)
    with pytest.raises(ValueError):
        qc._image(_png((248, 172)))
    with pytest.raises(ValueError):
        qc._image(b"not a png")
    assert qc.landmark_runtime.SLOT.acquire(blocking=False)
    try:
        with pytest.raises(ValueError, match="正在运行"), qc._workspace():
            pass
    finally:
        qc.landmark_runtime.SLOT.release()


def test_recheck_gap_requires_pixels_and_same_shot(vision, monkeypatch):
    import numpy as np
    from prop_motion import anatomy_recheck as gap

    frames = np.zeros((3, 100, 100, 3), np.uint8)
    r = dict(
        head=[45, 10],
        center=[32, 60],
        guard=[30, 58],
        radius=12,
        end=[50, 42],
        mirror=True,
        hand="Right",
        arm="Right",
        issues=[],
    )
    rows = [[r], [], [r]]
    monkeypatch.setattr(gap.repair, "inspect", lambda *args: [])
    assert gap.fill(None, frames, rows, [(0, 3)]) == 2 and not rows[1]
    monkeypatch.setattr(gap.repair, "inspect", lambda *args: [r])
    assert gap.fill(None, frames, rows, [(0, 1), (1, 3)]) == 0 and not rows[1]
    assert gap.fill(None, frames, rows, [(0, 3)]) == 1 and rows[1][0]["retry"] == "smooth"
    assert not gap.repair.same_grips([r], [])
    assert not gap.repair.same_grips([r], [dict(r, hand="Left")])
    assert not gap.repair.same_grips([r], [dict(r, issues=["wrist"])])
    assert gap.repair.same_grips([r], [r])
    wrong = iter([[dict(r, issues=["reversal"])], [r]])
    monkeypatch.setattr(gap.repair, "inspect", lambda *args: next(wrong))
    assert not gap.verify(None, frames[0], [r])[0]
