"""Independent geometry and safety checks for marker-free prop previews."""

import json

import pytest

from services.training_pkg import prop_motion_preview as motion


def spec(mode="draw"):
    return dict(
        proof="c" * 64,
        size=(320, 256),
        auto=mode,
        tracks=[
            dict(template=3, version=4, component=name, marks=[])
            for name in (["guard", "sheath"] if mode == "draw" else ["guard"])
        ],
    )


def test_manual_empty_mixed_and_incomplete_rejected():
    for mode in ("draw", "swing"):
        assert motion.Clip.model_validate(spec(mode)).auto == mode
    bad = spec("swing")
    guard = bad["tracks"][0]
    for patch in [
        dict(auto=None),
        dict(auto="draw"),
        dict(auto="other"),
        dict(tracks=[dict(guard, component="hilt")]),
        dict(tracks=[dict(guard, span=[10, 90])]),
        dict(tracks=spec()["tracks"]),
        dict(
            tracks=[
                dict(guard, marks=[dict(frame=0, corners=[[20, 20], [60, 20], [60, 90], [20, 90]])])
            ]
        ),
    ]:
        with pytest.raises(ValueError):
            motion.Clip.model_validate(dict(bad, **patch))


def test_invalid_motion_receipt(tmp_path):
    request = motion.Clip.model_validate(spec("swing"))
    report = dict(
        video=dict(
            count=2,
            width=320,
            height=256,
            sha256="x",
            raster=dict(
                profile=["yuv420p", "601", False, "planar8-q14-v1"],
                sha256="1" * 64,
                frames=["2" * 64] * 2,
            ),
        ),
        engine="flow-9",
        frames=[dict(outside=0)] * 2,
        tracks=dict(guard=dict(rows=[dict(painted=0)] * 2, marks=[])),
    )
    for auto in [
        {},
        dict(mode="swing", seams=[None, None], mounts=[dict(state="hidden", point=[1, 1])] * 2),
        dict(
            mode="swing",
            seams=[None, dict(before=1, after=0)],
            mounts=[dict(state="hidden", point=None)] * 2,
        ),
    ]:
        (tmp_path / "report.json").write_text(
            json.dumps(
                dict(
                    report,
                    auto=dict(
                        cuts=[0], support=[None] * 2, tones=[None] * 2, links=[None] * 2, **auto
                    ),
                )
            )
        )
        with pytest.raises(ValueError):
            motion._result(tmp_path, "x", request)


def test_cut_and_flow_shorten_and_refuse(monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import temporal

    grays = np.zeros((9, 96, 96), np.uint8)
    grays[5:] = 180
    assert list(temporal.shots(grays)) == [(0, 5), (5, 9)]
    q = temporal.rectangle([35, 30], [0, 1], 20, 30)

    def walk(gs, start, stop, step, quad):
        for i in range(start + step, stop, step):
            yield i, quad

    monkeypatch.setattr(temporal, "walk", walk)
    recovered, states = temporal.stabilize(grays[:3], [q, None, q])
    assert states[1] == "recovered" and np.allclose(recovered[1], q)
    for qs in ([q, None, q + 15], [q, None, None], [q] + [None] * 6 + [q]):
        fixed, labels = temporal.stabilize(grays[: len(qs)], qs)
        assert fixed[1] is None and labels[1] in ("lost", "conflict")
    assert temporal.stabilize(grays[:3], [q, None, q], 0)[0][1] is None


def test_silver_requires_both_rims_and_dark_tail():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import seam

    frame = np.zeros((80, 160, 3), np.uint8)
    frame[35:46, 20:120] = [36, 31, 27]
    frame[35:46, 18:40] = [210, 170, 100]
    frame[35:46, 40:66] = [225, 225, 225]
    frame[35:46, 66:74] = [210, 170, 100]
    gap = seam.between(frame, [20, 40], [1, 0], 10)
    assert gap and 24 <= gap["length"] <= 28
    for a, b in ((18, 40), (66, 74), (75, 100)):
        variant = frame.copy()
        variant[35:46, a:b] = 225
        assert not seam.between(variant, [20, 40], [1, 0], 10)


def test_belt_no_single_seed_or_blind_propagation(monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import belt

    frames = np.zeros((7, 120, 120, 3), np.uint8)
    gs = np.random.default_rng(43).integers(0, 255, (7, 120, 120), dtype=np.uint8)
    p = [55, 66]
    monkeypatch.setattr(belt, "_seeds", lambda f: [p] + [None] * 6)
    assert not any(o["point"] for o in belt.locate(frames, gs))
    monkeypatch.setattr(belt, "_seeds", lambda f: [p, p] + [None] * 5)
    matches = iter([p, p, None, p, None, p, p])
    monkeypatch.setattr(belt, "_match", lambda *args: next(matches))
    rows = belt.locate(frames, gs)
    assert [r["state"] for r in rows] == [
        "seen",
        "seen",
        "hidden",
        "hidden",
        "hidden",
        "recovered",
        "recovered",
    ]


def test_auto_flat_negative_and_isolated_detection(monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import blade, engine

    frames = np.full((4, 96, 128, 3), 38, np.uint8)
    cfg = motion.Clip.model_validate(spec()).model_dump()
    hit = dict(support=55,guard=[35, 50], end=[78, 50], width=10, grip=0.35)
    for data in [[None] * 4, [None, hit, None, None]]:
        seq = iter(data)
        monkeypatch.setattr(blade, "proposals", lambda f: [x] if (x := next(seq)) else [])
        tracks, auto = engine._measure(frames, cfg)
        assert not any(auto["seams"])
        for i, frame in enumerate(frames):
            fixed, _, stats = engine._paint(frame, i, {}, tracks, 0.8, auto)
            assert np.array_equal(frame, fixed) and stats["outside"] == 0


def test_review_marker_never_in_output_and_occluder_exclusion(monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import masks, engine, temporal

    frame = np.full((72, 96, 3), 60, np.uint8)
    shape = np.ones((72, 96), bool)
    hand = np.zeros_like(shape)
    sleeve = np.zeros_like(shape)
    hand[:, 35:40] = True
    sleeve[35:45] = True
    monkeypatch.setattr(
        masks, "layer", lambda *args: ((slice(None), slice(None)), frame + 50, shape, hand, sleeve)
    )
    q = temporal.rectangle([45, 40], [0, 1], 15, 30)
    tracks = dict(guard=dict(rows=[dict(state="ok", corners=q.tolist())]))
    auto = dict(seams=[None], mounts=[dict(point=[36, 35])])
    fixed, review, stats = engine._paint(frame, 0, {"guard": None}, tracks, 0.8, auto)
    assert stats["changed"] > 0 and stats["outside"] == 0
    assert np.array_equal(fixed[hand | sleeve], frame[hand | sleeve])
    assert not np.array_equal(fixed, review)


def test_disc_needs_both_wings_and_preserves_blade_axis():
    np = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    from prop_motion import automatic

    frame = np.full((96, 96, 3), 10, np.uint8)
    frame[20:62, 43:54] = [90, 119, 102]
    frame[54:61, 18:53] = [90, 119, 102]
    assert automatic.crossbar(frame, [48, 48], [0, 1], 16) is None
    frame[54:61, 53:79] = [90, 119, 102]
    center = automatic.crossbar(frame, [48, 48], [0, 1], 16)
    assert center is not None and center[0] == 48 and abs(center[1] - 57) < 1
