"""同一份词表驱动编辑器、候选写入、台词和角色音色的验收。"""
import json
from pathlib import Path

from repositories.audio import clips
from repositories.content import assets, shots
from services.asset_matching import AssetIndex
from services.audio import _resolve_character_voice
from test_extraction_import import load, shot_url
from test_extraction_import import plan as plan


def test_matching_corpus_and_typed_references():
    data = json.loads(Path(__file__).with_name("asset_matching_cases.json").read_text())
    index = AssetIndex(data["assets"])
    for text, ids in data["cases"]:
        assert sorted({c["id"] for word in index.scan(text) for c in index.choices(word)}) == ids
    assert index.choices("岑听澜", bound=[2])[0]["id"] == 2
    hits = index.shot({"scene": "长桥", "summary": "长桥亮灯", "dialogue": ["长桥：走吧"], "asset_refs": ["灯"]})
    assert sorted(c["id"] for h in hits for c in h["candidates"]) == [4, 5, 7]


def _setup(plan, aliases, summary="阿澜走过长桥"):
    c, pid, eid, url, data = plan
    names = [assets.create(pid, "character", name, "", "", ["阿澜"])["id"] for name in aliases]
    scene = assets.create(pid, "scene", "长桥", "", "", [])["id"]
    assets.create(pid, "character", "长桥", "", "", [])
    raw = json.loads(data["raw"])
    raw["shots"][0].update(summary=summary, dialogue=["阿澜（小声）：等等我。"], asset_refs=["阿澜"])
    run, entries = load(c, url, {**data, "raw": json.dumps(raw)})
    body = {"item_ids": [entries[2]["id"]], "include_dialogue": True}
    return names, scene, shot_url(run), shot_url(run).replace("import-shots", "shot-matches"), body


def test_alias_preview_matches_commit_and_voice(plan, fresh_project):
    c, pid, eid, _, _ = plan
    assets.create(fresh_project("editor"), "character", "其他项目", "", "", ["阿澜"])
    ids, scene, url, preview, body = _setup(plan, ["岑听澜"])
    result = c.post(preview, json=body).json()
    assert not shots.list_by_episode(eid)
    match, = [r for r in result["matches"] if r["token"] == "阿澜"]
    assert [a["id"] for a in match["candidates"]] == ids
    assert match["candidates"][0]["via"] == "alias"
    added = c.post(url, json={**body, "match_digest": result["digest"]})
    assert added.status_code == 200, added.text
    shot, = shots.list_by_episode(eid)
    assert set(json.loads(shot["asset_ids"])) == {ids[0], scene}
    assert clips.list(pid)[0]["speaker"] == "岑听澜"
    assert _resolve_character_voice(pid, "阿澜", shot["id"])[1]["asset_id"] == ids[0]


def test_alias_choice_survives_both_characters_in_one_shot(plan):
    c, pid, eid, _, _ = plan
    ids, _, url, preview, body = _setup(plan, ["听澜", "雨橙"], "听澜与雨橙一起走过长桥")
    result = c.post(preview, json=body).json()
    body.update(bindings=[dict(item_id=body["item_ids"][0], token="阿澜", kind="character", asset_id=ids[1])],
                match_digest=result["digest"])
    assert c.post(url, json=body).status_code == 200
    shot, = shots.list_by_episode(eid)
    assert set(ids).issubset(json.loads(shot["asset_ids"]))
    clip, = clips.list(pid)
    assert clip["speaker"] == "雨橙"
    assert _resolve_character_voice(pid, clip["speaker"], shot["id"])[1]["asset_id"] == ids[1]


def test_ambiguous_alias_requires_explicit_visible_id_and_checks_drift(plan):
    c, pid, eid, _, _ = plan
    ids, scene, url, preview, body = _setup(plan, ["听澜", "雨橙"])
    assert not _resolve_character_voice(pid, "阿澜", None)[1]
    match = c.post(preview, json=body).json()
    assert c.post(url, json=body).status_code == 409
    body.update(bindings=[dict(item_id=body["item_ids"][0], token="阿澜", kind="character", asset_id=scene)],
                match_digest=match["digest"])
    assert c.post(url, json=body).status_code == 409
    assert not shots.list_by_episode(eid) and not clips.list(pid)
    body["bindings"][0]["asset_id"] = ids[1]
    assets.create(pid, "character", "陆遥", "", "", ["阿澜"])
    assert c.post(url, json=body).status_code == 409
    body["match_digest"] = c.post(preview, json=body).json()["digest"]
    assert c.post(url, json=body).status_code == 200
    shot, = shots.list_by_episode(eid)
    assert json.loads(shot["asset_ids"]) == [scene, ids[1]]
    assert clips.list(pid)[0]["speaker"] == "雨橙"
    assert _resolve_character_voice(pid, "阿澜", shot["id"])[1]["asset_id"] == ids[1]
