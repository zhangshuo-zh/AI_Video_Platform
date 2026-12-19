"""Temporary motion previews cannot mutate an approved reference or bypass the review queue."""

import hashlib
import json

import pytest

from services.training_pkg import prop_motion_preview as motion
from tests.test_training_parts import BOX, register
from tests.test_training_repair import candidate, current
from tests.test_training_storage import training as training


def clip(template=1, proof="1" * 64):
    return dict(
        proof=proof,
        size=[320, 256],
        tracks=[
            dict(template=template, version=1, component="hilt", marks=[dict(frame=0, corners=BOX)])
        ],
    )


def test_motion_input():
    spec = clip()
    first = spec["tracks"][0]
    assert motion.Clip.model_validate(spec).tracks[0].span == (0, 100)
    for patch in [
        dict(size=[301, 200]),
        dict(size=[1280, 1000]),
        dict(smooth=2),
        dict(proof="../"),
        dict(tracks=[first, first]),
        dict(tracks=[first, dict(first, version=2, component="guard")]),
        dict(tracks=[dict(first, marks=first["marks"] * 2)]),
        dict(tracks=[dict(first, marks=[dict(frame=121, corners=BOX)])]),
        dict(tracks=[dict(first, marks=[dict(frame=0, corners=BOX[::-1][:2] + BOX[:2])])]),
        dict(
            tracks=[
                dict(first, marks=[dict(frame=0, corners=[[0, 0], [307, 0], [307, 245], [0, 245]])])
            ]
        ),
    ]:
        with pytest.raises(ValueError):
            motion.Clip.model_validate(dict(spec, **patch))


def submit(c, api, spec):
    return c.post(
        api + "/track",
        data={"spec": json.dumps(spec)},
        files={"file": ("test.mp4", b"source", "video/mp4")},
    )


def test_motion_review_and_stale_version(training, as_role, monkeypatch):
    folders = []
    mode = "ok"
    with as_role("admin") as c:
        item, api, _ = candidate(c, training)
        request, b = register(c, training, item, api)
        spec = clip(b["id"], item["proof"])
        before = current(c, training)

        def run(folder):
            folders.append(folder)
            assert (folder / "hilt.png").is_file()
            assert (
                json.loads((folder / "plan.json").read_text())["tracks"][0]["component"] == "hilt"
            )
            if mode == "rebind":
                update = dict(request, template=b["id"], version=1, component="guard")
                assert c.post(api + "/template", json=update).status_code == 200
            source = (folder / "input.mp4").read_bytes()
            report = dict(
                video=dict(
                    count=2, width=320, height=256, sha256=hashlib.sha256(source).hexdigest()
                ),
                frames=[dict(outside=int(mode == "outside"))] * 2,
                tracks=dict(hilt=dict(rows=[{}, {}])),
            )
            (folder / "report.json").write_text(json.dumps(report))
            for key in ("review", "fixed"):
                (folder / (key + ".mp4")).write_bytes(b"0000ftyp" + key.encode())

        monkeypatch.setattr(motion, "_run", run)
        assert submit(c, api, dict(spec, proof="0" * 64)).status_code == 409
        assert not folders
        mode = "outside"
        assert submit(c, api, spec).status_code == 409
        mode = "ok"
        res = submit(c, api, spec)
        assert res.status_code == 200, res.text
        receipt = res.json()["report"]
        assert receipt["request"]["tracks"][0]["marks"][0]["frame"] == 0
        assert receipt["sha256"]["fixed"] == hashlib.sha256(b"0000ftypfixed").hexdigest()
        assert current(c, training)["proof"] == before["proof"]
        mode = "rebind"
        assert submit(c, api, spec).status_code == 409
        assert submit(c, api, spec).status_code == 409
        assert len(folders) == 3 and all(not f.exists() for f in folders)


def test_motion_busy():
    assert motion._SLOT.acquire(blocking=False)
    try:
        with pytest.raises(ValueError, match="已有短片"):
            motion.preview(1, 1, 1, json.dumps(clip()), None)
    finally:
        motion._SLOT.release()
