"""Independent prop evidence, motion compensation and reproducible input receipts."""

from types import SimpleNamespace

import pytest

from services.training_pkg.prop_motion_preview import _check_motion


@pytest.fixture
def np():
    return pytest.importorskip("numpy")


def test_luma_and_chroma_ranges(np):
    from prop_motion.raster import convert

    y = np.array([[16, 235], [16, 235]], np.uint8)
    neutral = np.array([[128]], np.uint8)
    for matrix in ("601", "709"):
        gray = convert(y, neutral, neutral, matrix, False)
        assert not gray[:, 0].any() and (gray[:, 1] == 255).all()
        assert np.array_equal(convert(y, neutral, neutral, matrix, True)[:, :, 1], y)
    red = np.array([[240]], np.uint8)
    studio = np.full_like(y, 81)
    assert convert(studio, neutral, red, "601", False)[0, 0].tolist() == [254, 0, 76]
    assert convert(studio, neutral, red, "709", False)[0, 0].tolist() == [255, 16, 76]
    with pytest.raises(ValueError, match="采样"):
        convert(y, neutral, y, "601", False)


def test_frame_receipts_ignore_stride_padding_and_detect_corruption(np):
    from prop_motion.raster import Decoder, verify

    class Plane(bytearray):
        def __init__(self, n, value, pad):
            self.width = self.height = n
            self.line_size = n + pad
            super().__init__(([value] * n + [pad] * pad) * n)

    decoder = Decoder()
    frame = SimpleNamespace(format=SimpleNamespace(name="yuv420p"), colorspace=2, color_range=1)
    for pad in (0, 14):
        frame.planes = [Plane(n, 128, pad) for n in (2, 1, 1)]
        data = decoder.unpack(frame)
    proof = decoder.receipt()
    assert proof["frames"][0] == proof["frames"][1]
    frames = np.frombuffer(data * 2, np.uint8).reshape(2, 2, 2, 3).copy()
    verify(frames, {"raster": proof})
    with pytest.raises(ValueError, match="逐帧"):
        verify(frames[:1], {"raster": proof})
    with pytest.raises(ValueError, match="逐帧"):
        verify(frames, {"raster": dict(proof, frames=["a" * 64] * 2)})
    frames[1, 0, 0, 2] += 1
    with pytest.raises(ValueError, match="逐帧"):
        verify(frames, {"raster": proof})
    frame.colorspace = 1
    with pytest.raises(ValueError, match="色彩"):
        decoder.unpack(frame)


def test_mouth_requires_grip_and_stops_at_first_miss(np):
    pytest.importorskip("cv2")
    from prop_motion import scabbard, temporal

    q = temporal.rectangle([65, 60], [1, 0], 18, 29.52)
    metal = np.full((140, 300, 3), 25, np.uint8)
    metal[51:70, 50:115] = (211, 170, 88)
    metal[51:70, 115:139] = (35, 36, 40)
    held = metal.copy()
    held[40:85, 139:183] = (210, 142, 110)
    poses = [q, q, None, None, None, None]
    labels = ["ok", "ok"] + ["lost"] * 4
    positions, states = scabbard.follow([held] * 4 + [metal, held], poses, labels)
    assert states[2:] == ["independent", "independent", "lost", "lost"]
    assert np.linalg.norm(positions[3][:2].mean(axis=0) - [50, 60]) < 2
    assert positions[4:] == [None, None]
    for state in ("conflict", "occluded"):
        assert scabbard.follow([held] * 3, poses[:3], ["ok", "ok", state])[0][2] is None
    assert scabbard.follow([held] * 2, poses[1:3], labels[1:3])[0][1] is None


def test_regularizer_keeps_velocity_and_isolates_lost_frames(np):
    pytest.importorskip("cv2")
    from prop_motion import ornament, temporal

    q = temporal.rectangle([60, 60], [1, 0], 25, 42)
    poses = [q + i * 2 for i in range(6)]
    grays = [np.zeros((160, 260), np.uint8)] * 9
    links = [None] * 9
    result = ornament.polish(poses + [None, q + 80, q + 80], grays, 1, links)
    assert np.allclose(result[:6], poses) and result[6] is None
    assert np.array_equal(result[7], q + 80)
    poses[2] += 4
    result = ornament.polish(poses, grays[:6], 1, links)
    assert np.linalg.norm(result[2] - poses[2]) > 0.1
    assert np.linalg.norm(np.diff(result, n=2, axis=0)) < np.linalg.norm(
        np.diff(poses, n=2, axis=0)
    )
    assert links == [None] * 9


def test_detail_transfer_respects_holes_and_missing_links(np):
    pytest.importorskip("cv2")
    from prop_motion import detail

    quad = [[1, 1], [1, 9], [9, 9], [9, 1]]
    original = np.zeros((3, 12, 12, 3), np.uint8)
    paint = original.copy()
    paint[:, 1:10, 1:10] = np.array([110, 80, 95])[:, None, None, None]
    paint[0, 4, 4] = paint[1, 5, 5] = 0
    source = [(f.copy(), None, {}) for f in paint]
    out = list(detail.finish(source, original, [(quad, quad), None, None], 1))
    assert [s["stabilized"] for _, _, s in out] == [79, 79, 0]
    for i, (rgb, _, _) in enumerate(out):
        assert not rgb[paint[i] == 0].any()
        assert np.array_equal(rgb[4:6, 4:6][[0, 1], [0, 1]], paint[i, [4, 5], [4, 5]])
    assert out[0][0][1, 1, 0] != paint[0, 1, 1, 0]
    assert np.array_equal(out[2][0], paint[2])


def test_invalid_auto_evidence_rejected():
    proof = dict(
        profile=["yuv420p", "601", False, "planar8-q14-v1"], sha256="1" * 64, frames=["2" * 64] * 3
    )
    auto = dict(tones=[None] * 3, support=[None] * 3, cuts=[0], links=[])
    rows = [dict(corners=[1], state=state) for state in ("ok", "ok", "independent")]
    report = dict(
        video=dict(raster=proof), auto=auto, tracks=dict(sheath=dict(rows=rows)), frames=[{}] * 3
    )
    _check_motion(report, 3, "draw")
    rows[-1]["opacity"] = -0.5
    with pytest.raises(ValueError, match="渐隐"):
        _check_motion(report, 3, "draw")
    rows[-1].pop("opacity")
    auto["cuts"] = [0, 1]
    with pytest.raises(ValueError, match="连续依据"):
        _check_motion(report, 3, "draw")
    auto["links"] = [True, None, None]
    with pytest.raises(ValueError, match="跨分段"):
        _check_motion(report, 3, "swing")
    rows[-1]["state"] = "ok"
    auto["links"][0] = None
    report["frames"][1] = dict(stabilized=10, painted=12)
    with pytest.raises(ValueError, match="相邻"):
        _check_motion(report, 3, "swing")
    proof["frames"].pop()
    with pytest.raises(ValueError, match="逐帧"):
        _check_motion(report, 3, "draw")


def test_taper_before_loss_does_not_bridge_cuts():
    pytest.importorskip("cv2")
    from prop_motion import scabbard

    rows = [dict(state=s) for s in ["ok", *(["independent"] * 4), "lost", "independent", "lost"]]
    scabbard.taper(rows, [0, 7])
    assert [row.get("opacity", 1) for row in rows] == [1, 1, 0.75, 0.5, 0.25, 1, 1, 1]
