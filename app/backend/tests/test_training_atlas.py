"""Acceptance of portable prop standards, role binding and ambiguous-track fail closed."""

from __future__ import annotations
import base64
from io import BytesIO
import json

from PIL import Image
import pytest

from services.training_pkg import prop_atlas, prop_motion_preview as motion
from tests.test_training_storage import training as training


def pack():
    def layer(i):
        out = BytesIO()
        Image.new("RGB", (80, 96), (111, 91 + i, 25)).save(out, "PNG")
        rect = [[2, 2], [72, 2], [72, 88], [2, 88]]
        return dict(
            origin="original" if i < 3 else "illustrated",
            corners=rect,
            outline=rect,
            png=base64.b64encode(out.getvalue()).decode(),
        )

    return dict(
        format="prop-atlas-1",
        name="青玉剑",
        views={v: layer(i) for i, v in enumerate(sorted(prop_atlas.SLOTS))},
    )


def add(client, training, asset=None):
    return client.post(
        training.api + "/atlases",
        data=dict(asset=asset or training.plan["samples"][0]["asset"]),
        files={"file": ("test.fvprop", json.dumps(pack()).encode())},
    )


def spec(key, proof):
    return motion.Clip(
        proof=proof,
        size=(180, 180),
        auto="draw",
        tracks=[dict(template=key, version=1, component=k, marks=[]) for k in ("guard", "sheath")],
    )


def test_library_requires_role_and_rechecks_revision(training, as_role, fresh_project, tmp_path):
    with as_role("admin") as client:
        assert add(client, training, 9223372036854775807).status_code == 409
        entry = add(client, training)
        assert entry.status_code == 200, entry.text
        k = entry.json()["id"]
        assert add(client, training).json() == dict(id=k, duplicate=True)
        listing = client.get(training.api + "/atlases").json()["items"]
        assert len(listing) == 1 and not listing[0]["approved"] and "package" not in listing[0]
        api = training.api + f"/atlases/{k}"
        other = f"/api/workbench/{fresh_project()}/training/atlases/{k}"
        assert client.get(other).status_code in (403, 404, 409)
        saved = client.get(api).json()
        assert prop_atlas.normalize(saved["package"].encode())[1] == saved["proof"]
        request = spec(k, saved["proof"])
        plan = prop_atlas.plan(training.project, k, request, tmp_path)
        assert not plan["atlas"]["approved"] and plan["grip"]
        assert {p.name for p in tmp_path.glob("*.png")} == {
            "guard.png",
            "sheath.png",
            "grip.png",
            "guard-side.png",
            "sheath-reverse.png",
            "sheath-end.png",
        }
        with pytest.raises(ValueError):
            prop_atlas.plan(training.project, k, spec(k, "e" * 64))
        with pytest.raises(ValueError):
            prop_atlas.plan(training.project, k, request.model_copy(update={"sample_views": True}))
        body = dict(version=1, proof=saved["proof"], approved=True)
        assert client.post(other + "/review", json=body).status_code in (403, 404, 409)
        assert client.post(api + "/review", json=body).json()["version"] == 2
        assert client.post(api + "/review", json=body).status_code == 409
        with pytest.raises(ValueError, match="版本"):
            prop_atlas.plan(training.project, k, request)
        assert (
            client.post(api + "/review", json=dict(body, approved=False, version=2)).json()[
                "version"
            ]
            == 3
        )
        assert not client.get(training.api + "/atlases").json()["items"][0]["approved"]


def test_standard_validation():
    value = pack()
    for key, field in [
        ("png", "file:///tmp/a.png"),
        ("origin", "approved"),
        ("outline", [[2, 1], [2, 18], [17, 200]]),
        ("corners", [[1, 1]] * 4),
    ]:
        with pytest.raises(ValueError):
            prop_atlas.normalize(json.dumps(pack_with(value, key, field)).encode())
    with pytest.raises(ValueError):
        prop_atlas.normalize(b"x" * (4194304 + 1))
    value["views"]["../file"] = value["views"].pop("side")
    with pytest.raises(ValueError):
        prop_atlas.normalize(json.dumps(value).encode())


def pack_with(value, key, field):
    patched = json.loads(json.dumps(value))
    patched["views"]["side"][key] = field
    return patched


def test_identity_blocks_all_layers_and_short_returns():
    rows = [dict(painted=0, state="conflict") for _ in range(5)]
    r = dict(
        auto=dict(cuts=[0], ownership=["overlap"] * 5, seams=[None] * 5),
        tracks=dict(guard=dict(rows=rows)),
        frames=[dict(painted=0, changed=0) for _ in rows],
    )
    motion._check_ownership(r)
    rows[2].update(painted=1)
    with pytest.raises(ValueError, match="归属"):
        motion._check_ownership(r)
    r["auto"]["ownership"] = ["matched"] * 5
    motion._check_ownership(r)
    r["auto"]["cuts"] = [0, 2]
    with pytest.raises(ValueError, match="连续"):
        motion._check_ownership(r)
    r["auto"]["cuts"] = [0]
    rows[2]["texture"] = dict(retain=1.2, source=1, reference=1)
    with pytest.raises(ValueError, match="纹样"):
        motion._check_ownership(r)


@pytest.fixture
def np():
    pytest.importorskip("cv2")
    return pytest.importorskip("numpy")


def hit(x, d=1):
    return dict(guard=[x, 64], end=[x + 120 * d, 64], width=10.0, support=100.0, grip=0.4)


def test_color_alone_and_split_ferrules_cannot_authorize(np):
    from prop_motion import ownership

    a, b = hit(100), hit(290, -1)
    frame = np.full((128, 400, 3), [43, 120, 50], np.uint8)
    assert ownership.choose(frame, [a, b], 60) == (None, "ambiguous")
    assert ownership.choose(frame, [a, b], None) == (None, "ambiguous")
    frame[:, 240:] = [30, 40, 130]
    assert ownership.choose(frame, [a, b], 60) == (a, "matched")
    assert ownership.choose(frame, [a, hit(132, -1)], 60)[1] == "overlap"
    assert ownership.distinct([a, hit(220, -1)]) == [a]


def test_gap_rechecks_grip_and_does_not_interpolate(np):
    from prop_motion import ownership

    a = hit(100)
    frame = np.random.default_rng(3).integers(0, 240, (128, 240, 3), dtype=np.uint8)

    def track(second):
        return ownership.returns([frame] * 10 + [second] * 3, [a] * 3 + [None] * 7 + [a] * 3)

    picks, states = track(frame)
    assert states[-3:] == ["returned"] * 3 and not any(picks[3:-3])
    picks, states = track(255 - frame)
    assert states[-3:] == ["unverified"] * 3 and not any(picks[3:])


def test_resumption_requires_unique_continuous_returns(np, monkeypatch):
    from prop_motion import scabbard, temporal

    f = np.zeros((10, 128, 180, 3), np.uint8)
    q = [temporal.rectangle([x, 60], [1, 0], 14, 22) for x in [54, 42, 21]]

    def replay(hits):
        indices = iter(hits)
        poses = q + [None] * 7
        labels = ["ok"] * 3 + ["lost"] * 7
        monkeypatch.setattr(
            scabbard, "locate", lambda *a, **kw: q[-1] if next(indices, False) else None
        )
        scabbard.resume(f, poses, labels)
        return labels

    assert replay([1, 1, 0, 1])[-4:] == ["lost"] * 4
    assert replay([1, 1, 1, 1])[-4:] == ["resumed"] * 4


def test_frequency_protection_preserves_local_engraving(np):
    from prop_motion import texture

    f = np.zeros((64, 64, 3), np.uint8) + 120
    f[::2] += 16
    allowed = np.ones(f.shape[:2], bool)
    ref = np.full_like(f, 120)
    r = {"view": "reverse"}
    result = texture.adapt(f, ref, allowed, r)
    assert 0.5 < r["texture"]["retain"] < 1
    assert result.std() > 0.86 * f.std()
    assert result.dtype == np.uint8
