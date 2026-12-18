"""Version compatibility, validation and rollback of the shared foley recipes."""
import hashlib
import io
import json
import wave
from copy import deepcopy

import pytest
from fastapi import HTTPException

from composition import foley_store as fs
from composition.foley_recipe import RAIN, groups_for


def _files(recipe):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", ""))
        stream.writeframes(bytes(round(48000 * recipe["duration"]) * 4))
    raw = data.getvalue()
    return [("stems", (f"{prefix}-{key}", raw, "audio/wav"))
            for prefix, collection in (("source", recipe["tracks"]), ("mix", groups_for(recipe)))
            for key in collection]


def _put(client, url, recipe, files=None):
    return client.put(url, data={"recipe": json.dumps(recipe)}, files=files or _files(recipe))


def _coast():
    return {"duration": 2, "tracks": {key: {"file": key + ".wav", "level_db": -25}
                                     for key in fs.SOURCES},
            "cues": [], "ring_tail": [1, .7], "ambience_dip": [0, .4, 1, .3, .5]}


def test_version_history_and_rollback(as_role, fresh_project, monkeypatch):
    monkeypatch.setenv("FASTVIDEO_PILOT_FOLEY_V2", "1")
    pid = fresh_project()
    url = f"/api/projects/{pid}/foley"
    with as_role("editor") as c:
        assert c.get(url).json() is None
        coast = _put(c, url, _coast()).json()
        cid = coast["revision"]
        folder = fs.revision_dir(pid, cid)
        before = (folder / "recipe.json").read_bytes()
        # Projects created before checksums existed remain usable without a rewrite.
        (folder / "tracks.json").unlink()
        rain = _put(c, url, RAIN).json()
        rid = rain["revision"]
        assert c.get(url).json() == rain
        assert c.get(url + "?revision=" + cid).json() == coast
        assert c.get(url + f"/{rid}/rain").status_code == 200
        assert c.get(url + f"/{cid}/rain").status_code == 404
        assert c.get(url + f"/{rid}/wind").status_code == 404
        assert c.get(url + "?revision=../latest").status_code == 404
        catalog = c.get(url + "?catalog=true").json()
        assert catalog["latest"] == rid and catalog["rain"] == RAIN
        assert {(v["version"], v["revision"]) for v in catalog["versions"]} == {(1, cid), (2, rid)}
        frozen, audio = fs.freeze(pid, rid, 6000)
        assert [a["speaker"] for a in audio] == ["窗边雨声", "脚步与杯盏", "远雷"]
        assert frozen["recipe"] == RAIN
        assert set(frozen["source_sha256"]) == set(RAIN["tracks"])
        assert all(a["kind"] == "sfx" and len(a["sha256"]) == 64 for a in audio)
        with pytest.raises(HTTPException, match="时长不一致"):
            fs.freeze(pid, rid, 5700)
        monkeypatch.setenv("FASTVIDEO_PILOT_FOLEY_V2", "0")
        assert c.get(url + "?catalog=true").json()["rain"] is None
        assert c.get(url + "?revision=" + rid).json() == rain
        assert c.get(url + f"/{rid}/thunder").status_code == 200
        assert _put(c, url, RAIN).status_code == 403
        with pytest.raises(HTTPException, match="试点已关闭"):
            fs.freeze(pid, rid, 6000)
        assert len(fs.freeze(pid, cid, 2000)[1]) == 4
        assert _put(c, url, _coast()).status_code == 200
        assert (folder / "recipe.json").read_bytes() == before


@pytest.mark.parametrize("mutate", [
    lambda r: r.update(version=3),
    lambda r: r.update(version=1),
    lambda r: r["tracks"].pop("cup"),
    lambda r: r["tracks"]["rain"].update(width=[-10, .2]),
    lambda r: r["groups"]["action"].update(members=["steps", "rain"]),
    lambda r: r["groups"]["window"].update(label="<script>"),
    lambda r: r["groups"]["thunder"].update(tail=[3, 0]),
    lambda r: r["groups"]["window"].update(duck="false"),
    lambda r: r["groups"].update({"../mix": {}}),
    lambda r: r["cues"][0].update(track="wind"),
    lambda r: r["cues"][0].update(at=5.99),
    lambda r: r["cues"][0].update(duck=[2, 0]),
    lambda r: r["cues"][0].update(source=[0, 10]),
    lambda r: r["cues"][0].update(id=r["cues"][1]["id"]),
    lambda r: r.update(ambience_dip=[1, 1, 1, 0, .3]),
    lambda r: r.update(preview_gain=float("inf")),
])
def test_invalid_layout_rejected_before_io(mutate):
    recipe = deepcopy(RAIN)
    mutate(recipe)
    with pytest.raises(HTTPException) as exc:
        fs.save(123, json.dumps(recipe), {})
    assert exc.value.status_code == 422 and "清单格式无效" in exc.value.detail


def test_missing_duplicate_and_tampered_track(as_role, fresh_project, monkeypatch):
    monkeypatch.setenv("FASTVIDEO_PILOT_FOLEY_V2", "1")
    pid = fresh_project()
    url = f"/api/projects/{pid}/foley"
    files = _files(RAIN)
    with as_role("editor") as c:
        assert _put(c, url, RAIN, files[:-1]).status_code == 422
        assert _put(c, url, RAIN, files + files[-1:]).status_code == 422
        assert fs.latest(pid) is None
        rid = _put(c, url, RAIN, files).json()["revision"]
        folder = fs.revision_dir(pid, rid)
        path = folder / "mix-thunder.wav"
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        assert fs.freeze(pid, rid, 6000)[1][-1]["sha256"] == before
        # Replace to avoid modifying other hardlinked files.
        replacement = folder / "modified.wav"
        replacement.write_bytes(path.read_bytes()[:-4] + b"abcd")
        replacement.replace(path)
        with pytest.raises(HTTPException, match="mix-thunder.*校验失败"):
            fs.freeze(pid, rid, 6000)
