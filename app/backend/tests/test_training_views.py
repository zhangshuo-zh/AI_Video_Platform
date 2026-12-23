"""Multi-view template privacy, continuity, re-entry, temporal transfer and receipts."""

import json

import pytest

from services.training_pkg import prop_parts, prop_motion_preview as motion
from tests.test_training_parts import BOX, register
from tests.test_training_repair import candidate, current
from tests.test_training_storage import training as training


def test_scope_versions_and_deleting_only_one_view(training, as_role):
    with as_role("admin") as client:
        item, api, _ = candidate(client, training)
        base, key = register(client, training, item, api)
        endpoint = api + "/template"

        def save(version, **kw):
            body = dict(base, template=key["id"], component="sheath", version=version)
            return client.post(endpoint, json={**body, **kw})

        assert save(1, view="end").status_code == 409
        assert save(1).status_code == 200
        assert save(2, view="end").json()["version"] == 3
        assert save(2, view="reverse").status_code == 409
        assert save(3, view="reverse").status_code == 200
        assert save(4, view="side", component="guard").status_code == 409
        assert save(4).status_code == 200
        t = current(client, training)["templates"][0]
        assert t["version"] == 5 and set(t["views"]["sheath"]) == {"reverse", "end"}
        assert save(5, view="reverse", action="remove", source=None).status_code == 200
        t = current(client, training)["templates"][0]
        assert list(t["views"]["sheath"]) == ["end"] and t["parts"]["sheath"]
        assert save(6, action="remove", source=None).status_code == 200
        t = current(client, training)["templates"][0]
        assert list(t["parts"]) == ["hilt"] and not t["views"]


def test_holdout_view_not_disclosed_or_exported():
    def src(name):
        return dict(source=dict(ref=name, corners=BOX), proof="a" * 64)

    part = dict(src("main.png"), views={"end": src("secret.png"), "reverse": src("ok.png")})
    data = [dict(id=5, asset=3, version=1, name="sword", parts=dict(sheath=part))]
    refs = {"main.png": "a" * 64, "ok.png": "a" * 64}
    row = dict(asset_id=3, spec=dict(sources=refs, repair_refs=refs))
    visible = prop_parts.visible(data, row)
    assert "secret" not in json.dumps(visible)
    assert visible[0]["views"]["sheath"]["reverse"]["ref"] == "ok.png"
    refs.pop("main.png")
    assert "ok.png" not in json.dumps(prop_parts.visible(data, row))


def test_invalid_view_and_manual_sampling():
    for key, view in [
        ("guard", "reverse"),
        ("sheath", "side"),
        ("hilt", "end"),
        ("sheath", "../main"),
    ]:
        with pytest.raises(ValueError):
            prop_parts.Change(component=key, template=1, version=1, view=view, proof="a" * 64)
    with pytest.raises(ValueError, match="临时参考"):
        motion.Clip(
            proof="0" * 64,
            size=(250, 240),
            sample_views=True,
            tracks=[
                dict(component="guard", template=1, version=1, marks=[dict(frame=0, corners=BOX)])
            ],
        )


@pytest.fixture
def np():
    lib = pytest.importorskip("numpy")
    pytest.importorskip("cv2")
    return lib


def test_angle_switch_requires_three_matches_and_resets_on_loss(np):
    from prop_motion import identity

    a = np.zeros((48, 48, 3), np.uint8)
    a[:24] = 255
    b = 255 - a
    box = np.float32([[2, 2], [45, 2], [45, 45], [2, 45]])
    f = [a, b, b, a, b, b, b, b, b, b]
    poses = [box] * len(f)
    poses[8] = None
    assert (
        identity.select(f, poses, (a, box), (b, box)) == ["main"] * 4 + ["side"] * 4 + ["main"] * 2
    )


def test_reentry_requires_an_exit_and_three_local_hits(np, monkeypatch):
    from prop_motion import reacquire, temporal

    frames = np.full((12, 128, 210, 3), (175, 151, 54), np.uint8)
    grays = frames[..., 0]

    def quad(x):
        return temporal.rectangle([x, 65], [1, 0], 35, 11)

    qs = [quad(i) for i in [68, 45, 20]] + [None] * 9
    labels = ["ok"] * 3 + ["lost"] * 9
    assert not reacquire.follow(frames, grays, qs, labels)

    def replay(hits):
        signals = iter(hits)
        monkeypatch.setattr(
            reacquire, "_find", lambda *a: dict(quad=quad(x)) if (x := next(signals, 0)) else None
        )
        return reacquire.follow(frames, grays, qs, labels)

    assert not replay([0, 0, 70, 85, 0, 110, 0, 0])
    assert not replay([80, 87, 181])
    assert set(replay([0, 0, 71, 79, 82])) == {5, 6, 7}
    qs[2] = quad(85)
    assert not replay([71, 79, 82])


def test_glint_without_grip_or_ambiguous_end_preserves_source(np, monkeypatch):
    from prop_motion import endface, temporal

    f = np.full((8, 140, 210, 3), 26, np.uint8)
    f[:, 60:78, 38:56] = [222, 180, 65]
    q = temporal.rectangle([68, 69], [1, 0], 20, 32)
    poses = [q, q, q] + [None] * 5
    labels = ["independent"] * 3 + ["lost"] * 5
    assert not endface.follow(f, poses, labels)

    def ambiguous(frame, last, width):
        return [(0.85, last, 1, 0.1), (0.79, last + [width, 0], 1, 0.11)]

    monkeypatch.setattr(endface, "candidates", ambiguous)
    assert not endface.follow(f, poses, labels)


def test_intermediate_holes_and_cuts_stop_all_donors(np):
    from prop_motion import detail

    fixed = np.full((5, 24, 24, 3), 80, np.uint8)
    fixed[1, 9, 9] = 0
    q = [[1, 1], [20, 1], [20, 20], [1, 20]]
    tiles = {i: detail.tile(np.zeros_like(f), f) for i, f in enumerate(fixed)}
    links = [(q, q), (q, q), None, (q, q), None]
    hits = list(detail._mapped(tiles, links, 0, 1, 3))
    assert len(hits) == 2 and all(not h[-1][9, 9] and h[-1][10, 9] for h in hits)
    assert not list(detail._mapped(tiles, links, 2, 1, 3))


def test_receipt_may_not_borrow_another_shot_or_paint_a_seed():
    def obs():
        return dict(
            state="reidentified",
            point=None,
            corners=BOX,
            reference="sample",
            view="side",
            painted=20,
            sample=1,
            observation=dict(point=[20, 20], metal=0.6, grip=0.23),
        )

    seed = dict(component="guard", view="side", applied=True, frame=1, corners=BOX)
    rows = [obs() for _ in range(6)]
    rows[1].update(reference="observe", painted=0)
    receipt = dict(
        video=dict(count=6),
        tracks=dict(guard=dict(rows=rows)),
        auto=dict(cuts=[0], views=dict(guard=[]), candidates=[seed]),
    )

    def check(enabled=True):
        motion._check_views(receipt, {"guard"}, (320, 256), {"guard": []}, enabled)

    check()
    with pytest.raises(ValueError, match="未启用"):
        check(False)
    receipt["auto"]["cuts"] = [0, 3]
    with pytest.raises(ValueError, match="跨镜头"):
        check()
    receipt["auto"]["cuts"] = [0]
    rows[1]["painted"] = 10
    with pytest.raises(ValueError, match="仅观察"):
        check()
