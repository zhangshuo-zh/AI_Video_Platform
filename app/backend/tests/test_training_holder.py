"""No model weights needed. Exercise role confusion, clipping, missing evidence and replay."""

import copy
import json
import pytest
from PIL import Image

import config
from db import get_conn
from services.training_pkg import prop_atlas, prop_holder, prop_motion_preview as preview
from tests.test_training_atlas import add, spec
from tests.test_training_storage import training as training


def test_cover_binding_pins_pixels_and_fails_closed(training, as_role, tmp_path, monkeypatch):
    sample = training.plan["samples"][0]
    asset = sample["asset"]
    ref = sample["ref"]
    with as_role("admin") as client:
        key = add(client, training).json()["id"]
        path = training.api + f"/atlases/{key}"
        assert not client.get(path).json()["binding"]["proof"]
        with get_conn() as c:
            c.execute(
                "UPDATE asset SET image_purposes=? WHERE id=?",
                (json.dumps({ref: "封面定妆"}), asset),
            )
        monkeypatch.setattr(prop_holder.joint_runtime, "installed", lambda: False)
        assert "环境" in client.get(path).json()["binding"]["note"]
        monkeypatch.setattr(prop_holder.joint_runtime, "installed", lambda: True)
        detail = client.get(path).json()
        digest = detail["binding"]["proof"]
        assert len(digest) == 64
        req = spec(key, detail["proof"]).model_copy(update={"holder": digest})
        assert prop_atlas.plan(training.project, key, req, tmp_path)["holder"] == digest
        assert (tmp_path / "portrait.png").is_file()
        with pytest.raises(ValueError, match="标准库"):
            preview._plan(training.project, key, req)
        Image.new("RGB", (256, 256), (1, 2, 3)).save(config.FILES_DIR / ref)
        with pytest.raises(ValueError, match="已变化"):
            prop_atlas.plan(training.project, key, req)
        assert prop_atlas.plan(training.project, key, spec(key, detail["proof"]))["holder"] is None


def test_clip_rejects_path_or_unbound_sampling():
    req = spec(2, "a" * 64).model_dump()
    for opt in [
        dict(holder="../head.png"),
        dict(holder="1" * 64, sample_views=True),
        dict(holder="1" * 64, auto=None),
        dict(palette=[0, 60]),
    ]:
        with pytest.raises(ValueError):
            preview.Clip.model_validate(req | opt)


def body(x, match):
    return dict(
        head=[x, 21],
        match=match,
        arms=[[[x - 12, 30, 0.91], [x - 20, 58, 0.82], [x - 10, 70, 0.92]]],
    )


def hand(x):
    return [[x - 10, 70]] + [[x + j % 4, 69 + j % 3] for j in range(20)]


def sword(x, support=55):
    return dict(guard=[x + 33, 70], end=[x + 170, 70], width=10.0, support=support, grip=0.8)


@pytest.fixture
def tracker():
    pytest.importorskip("cv2")
    from prop_motion import holder

    return holder


def test_same_swords_cross_and_actor_completely_leaves(tracker):
    a, b = body(50, [1, 0.97]), body(315, [0.35, 0.02])
    before = dict(people=[b, a], hands=[hand(315), hand(50)])
    blank = dict(people=[b], hands=[hand(315)])
    after = dict(people=[body(50, b["match"]), body(315, a["match"])], hands=[hand(50), hand(315)])
    obs = [before] * 5 + [blank] * 9 + [after] * 7
    hits = (
        [[sword(315, 90), sword(50)]] * 5 + [[sword(315)]] * 9 + [[sword(50, 100), sword(315)]] * 7
    )
    picks, states, marks = tracker.resolve(obs, hits, (520, 190))
    assert [p["guard"][0] if p else None for p in picks] == [83] * 5 + [None] * 9 + [348] * 7
    assert states == ["matched"] * 5 + ["unresolved"] * 9 + ["returned"] * 3 + ["matched"] * 4
    assert marks[10] == dict(reason="absent") and len(marks[14]["hand"]) == 21


def test_identity_conflict_and_wrong_arm_block(tracker):
    a = body(50, [1, 1])
    for other, cause in [(body(315, [1, 0.9]), "lookalike"), (body(50, [0, 0]), "hand")]:
        hit, rec = tracker.identify(
            dict(people=[a, other], hands=[hand(50)]), [sword(50)], (510, 150)
        )
        assert hit is None and rec["reason"] == cause
    assert (
        tracker.identify(dict(people=[a], hands=[hand(310)]), [sword(310)], (510, 150))[0] is None
    )
    assert tracker.identify(dict(people=[a], hands=[hand(50)]), [sword(182)], (510, 150))[0] is None


def test_hand_continuity_may_support_only_two_missing_edges(tracker):
    obs = dict(people=[body(50, [1, 1])], hands=[hand(50)])
    h = [sword(50)]
    for gap in [1, 2, 3]:
        data = [obs] * (6 + gap)
        candidates = [h] * 3 + [[]] * gap + [h] * 3
        _, states, rows = tracker.resolve(data, candidates, (510, 150))
        assert (rows[3]["reason"] == "flow") == (gap <= 2)
        assert (states[3] == "matched") == (gap <= 2)
        other = dict(people=[*obs["people"], body(315, [0, 0])], hands=obs["hands"])
        data[3] = other
        assert tracker.resolve(data, candidates, (510, 150))[1][3] == "unresolved"
    assert tracker.resolve([obs] * 2, [h] * 2, (510, 150))[1] == ["unresolved"] * 2


def test_evidence_receipt_rejects_dropped_joints_and_cut(tracker):
    obs = dict(people=[body(50, [1, 1])], hands=[hand(50)])
    h = [sword(50)]
    picks, states, rows = tracker.resolve([obs] * 7, [h] * 3 + [[]] + [h] * 3, (510, 150))
    report = dict(
        frames=[{}] * 7,
        auto=dict(mode="swing", cuts=[0], ownership=states, holder=rows),
        tracks=dict(
            guard=dict(
                rows=[dict(raw=p, painted=40, state="ok" if p else "recovered") for p in picks]
            )
        ),
    )
    prop_holder.validate(report, (510, 150), True)
    for change in [
        lambda a: a["holder"][1]["hand"].pop(),
        lambda a: a["cuts"].append(4),
        lambda a: a["holder"][3].update(width=float("nan")),
        lambda a: a["holder"].pop(),
        lambda a: a["ownership"].__setitem__(3, "unresolved"),
    ]:
        bad = copy.deepcopy(report)
        change(bad["auto"])
        with pytest.raises(ValueError):
            prop_holder.validate(bad, (510, 150), True)


def test_finger_hull_and_steel_reserved(tracker):
    import numpy as np

    mask = np.zeros((150, 510), np.bool_)
    record = dict(hand=hand(50), nearby=[hand(315)], width=10, blade=[[83, 70], [220, 70]])
    tracker.protect(mask, record)
    assert mask[70, 50] and mask[70, 315] and not mask[70, 82]
    shape = np.ones_like(mask)
    tracker.steel(shape, np.zeros(2), record)
    assert shape[70, 83] and not shape[70, 141] and shape[108, 108]
