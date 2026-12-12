"""资产中心封版的行为测试（指令 §九 的后端那一半）。

三条最值得盯的：
- 全局资产的重名必须拦得住——SQLite 认为 NULL 互不相等，
  0012 把唯一索引拆成两条部分索引就是为了这件事。
- 删项目不能删掉全局资产（指令 §5.3）。机制是外键按 project_id = ? 匹配、
  NULL 比不中，所以这条测的是"我没写错注释"。
- 被镜头引用的资产不给删，且不给 force 旁路。
"""
import json
import uuid

import pytest

from db import get_conn


def _png() -> bytes:
    return bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                         "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")


def _mk_asset(client, pid, **over):
    body = {"kind": "character", "name": f"角色_{uuid.uuid4().hex[:6]}", **over}
    r = client.post(f"/api/projects/{pid}/assets", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- 全局资产池
def test_全局资产只有管理员能建(as_role, fresh_project):
    pid = fresh_project("editor")
    name = f"全局_{uuid.uuid4().hex[:6]}"
    denied = as_role("editor").post(f"/api/projects/{pid}/assets",
                                    json={"kind": "scene", "name": name, "scope": "global"})
    assert denied.status_code == 403, denied.text
    assert "全局" in denied.json()["detail"]

    ok = as_role("admin").post(f"/api/projects/{pid}/assets",
                               json={"kind": "scene", "name": name, "scope": "global"})
    assert ok.status_code == 201, ok.text
    assert ok.json()["project_id"] is None, "全局资产的归属必须是 NULL"


def test_两条全局资产同名要拦住(as_role, fresh_project):
    """部分唯一索引的验收点：SQLite 里 NULL 彼此不相等，
    一条 (project_id, kind, name) 唯一索引对全局资产等于不设防。"""
    pid = fresh_project("editor")
    c = as_role("admin")
    name = f"同名的灯_{uuid.uuid4().hex[:6]}"
    first = c.post(f"/api/projects/{pid}/assets",
                   json={"kind": "prop", "name": name, "scope": "global"})
    assert first.status_code == 201
    dup = c.post(f"/api/projects/{pid}/assets",
                 json={"kind": "prop", "name": name, "scope": "global"})
    assert dup.status_code == 409, "全局池里重名必须撞唯一约束"


def test_不同范围可以同名(as_role, fresh_project):
    """全局有一条"掌灯人"、项目里也有一条"掌灯人"是允许的——
    指令 §4.2 的唯一性口径是"同归属范围、同类型内"。"""
    pid = fresh_project("editor")
    name = f"复用角色_{uuid.uuid4().hex[:6]}"
    g = as_role("admin").post(f"/api/projects/{pid}/assets",
                              json={"kind": "character", "name": name, "scope": "global"})
    assert g.status_code == 201
    own = as_role("editor").post(f"/api/projects/{pid}/assets",
                                 json={"kind": "character", "name": name})
    assert own.status_code == 201, own.text
    assert own.json()["project_id"] == pid


def test_全局资产人人可读不可改(as_role, fresh_project):
    pid = fresh_project("editor")
    g = _mk_asset(as_role("admin"), pid, scope="global")
    c = as_role("editor")
    assert c.get(f"/api/assets/{g['id']}").status_code == 200
    r = c.put(f"/api/assets/{g['id']}", json={**g, "summary": "偷偷改一下"})
    assert r.status_code == 403, "能查看绝不等于能修改（指令 §5.3）"


def test_列表按范围筛(as_role, fresh_project):
    pid = fresh_project("editor")
    own = _mk_asset(as_role("editor"), pid)
    glob = _mk_asset(as_role("admin"), pid, scope="global")
    c = as_role("editor")
    ids = lambda scope: {a["id"] for a in
                         c.get(f"/api/projects/{pid}/assets", params={"scope": scope}).json()}
    # 用包含而不是集合相等：整个 session 共用一个库，别的用例也建过全局资产，
    # 写 == 等于假设库里只有自己，那是测试的错不是产品的错
    assert own["id"] in ids("all") and glob["id"] in ids("all")
    assert own["id"] in ids("project") and glob["id"] not in ids("project")
    assert glob["id"] in ids("global") and own["id"] not in ids("global")
    bad = c.get(f"/api/projects/{pid}/assets", params={"scope": "whatever"})
    assert bad.status_code == 422


def test_删项目不会删掉全局资产(as_role, fresh_project):
    """机制上靠外键：全局行的 project_id 是 NULL，CASCADE 匹配不到它。
    这条测试存在的意义是——将来有人"顺手"改成先删 asset 再删 project，这里会红。"""
    pid = fresh_project("admin")
    g = _mk_asset(as_role("admin"), pid, scope="global")
    r = as_role("admin").request("DELETE", f"/api/projects/{pid}",
                                 params={"confirm": as_role("admin").get(
                                     f"/api/projects/{pid}/summary").json()["name"]})
    assert r.status_code == 204, r.text
    assert as_role("editor").get(f"/api/assets/{g['id']}").status_code == 200, "全局资产被误删了"


# ---------------------------------------------------------------- 编辑
def test_asset_english_prompt_round_trip(as_role, fresh_project):
    pid = fresh_project("editor")
    editor = as_role("editor")
    assert _mk_asset(editor, pid)["consistency_prompt_en"] == ""
    chinese = "黄铜表壳，边缘磨损"
    english = "brushed brass case, worn rim"
    asset = _mk_asset(editor, pid, consistency_prompt=chinese, consistency_prompt_en="  " + english + "  ")
    path = f"/api/assets/{asset['id']}"
    assert asset["consistency_prompt_en"] == english
    assert editor.get(path).json()["consistency_prompt_en"] == english

    payload = {"kind": asset["kind"], "name": asset["name"], "consistency_prompt": chinese}
    long_prompt = "antique brass, " * 220
    updated = editor.put(path, json={**payload, "consistency_prompt_en": long_prompt})
    assert updated.status_code == 200, updated.text
    assert updated.json()["consistency_prompt_en"] == long_prompt[:3000]
    assert updated.json()["version"] != asset["version"]
    listed = editor.get(f"/api/projects/{pid}/assets").json()
    stored = next(row for row in listed if row["id"] == asset["id"])
    assert (stored["consistency_prompt"], stored["consistency_prompt_en"]) == (chinese, long_prompt[:3000])
    assert editor.put(path, json=payload).json()["consistency_prompt_en"] == long_prompt[:3000]
    assert editor.put(path, json={**payload, "consistency_prompt_en": ""}).status_code == 200
    assert editor.get(path).json()["consistency_prompt_en"] == ""
    assert _mk_asset(editor, pid, consistency_prompt_en=long_prompt)["consistency_prompt_en"] == long_prompt[:3000]


def test_refine_returns_both_prompts(as_role, fresh_project, monkeypatch):
    from services import asset_random

    english = (
        "round brass pocket watch with a narrow raised rim, hinged lid engraved with three concentric rings, "
        "small winding crown set above the face, fine scratches along the edge of the case, "
        "brushed metal catching a soft warm reflection, matching proportions and placement of every visible part "
        "across front and side views"
    )
    chinese = "圆形黄铜怀表，窄凸缘，翻盖刻有三圈同心纹，顶部旋钮，边缘有细划痕，拉丝金属反射暖光，各视角比例一致"

    def ollama(instruction, model, deadline):
        assert "怀表" in instruction and "image_prompt_en" in instruction
        return json.dumps({"prompt": chinese, "image_prompt_en": english}), "local-model"

    monkeypatch.setattr(asset_random, "_run_ollama", ollama)
    pid = fresh_project("editor")
    response = as_role("editor").post(f"/api/projects/{pid}/assets/refine-prompt", json={
        "kind": "prop", "draft_prompt": "怀表", "execution_mode": "local",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["prompt"], data["image_prompt_en"]) == (chinese, english)
    assert (data["provider"], data["model"]) == ("ollama", "local-model")


def test_translate_prompt_routes_and_checks_write_access(client, as_role, fresh_project, monkeypatch):
    from services import asset_random

    pid = fresh_project("editor")
    path = f"/api/projects/{pid}/assets/translate-prompt"
    chinese = "黄铜表壳，边缘磨损"
    english = "brass watch case, worn rim"
    payload = {"kind": "prop", "consistency_prompt": chinese, "execution_mode": "cloud",
               "provider_code": "gemini", "model_code": "test-model"}
    calls = []

    def gemini(instruction, model, deadline):
        calls.append(model)
        assert chinese in instruction and "道具" in instruction and "FLUX/SDXL" in instruction
        return json.dumps({"image_prompt_en": english}), model

    monkeypatch.setattr(asset_random, "_run_gemini", gemini)
    assert client.post(path, json=payload).status_code == 401
    assert as_role("viewer").post(path, json=payload).status_code == 403
    assert as_role("outsider").post(path, json=payload).status_code == 404
    editor = as_role("editor")
    assert editor.post(path, json={**payload, "consistency_prompt": "   "}).status_code == 422
    assert not calls
    response = editor.post(path, json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {"image_prompt_en": english, "provider": "gemini", "model": "test-model"}
    assert calls == ["test-model"]


@pytest.mark.parametrize(("route", "english"), [
    ("refine-prompt", None),
    ("refine-prompt", "brass " * 49),
    ("refine-prompt", "brass " * 141),
    ("refine-prompt", "brass " * 50 + "黄铜"),
    ("translate-prompt", "brass case, 黄铜"),
    ("translate-prompt", "brass case with a worn edge"),
])
def test_invalid_model_prompt_is_rejected(as_role, fresh_project, monkeypatch, route, english):
    from services import asset_random

    reply = {"prompt": "黄铜外壳"}
    if english is not None:
        reply["image_prompt_en"] = english
    monkeypatch.setattr(asset_random, "_run_ollama", lambda *_: (json.dumps(reply), "local-model"))
    pid = fresh_project("editor")
    source_field = "draft_prompt" if route == "refine-prompt" else "consistency_prompt"
    response = as_role("editor").post(f"/api/projects/{pid}/assets/{route}", json={
        "execution_mode": "local", source_field: "黄铜外壳",
    })
    assert response.status_code == 502, response.text


def test_整体编辑生效并带标签别名(as_role, fresh_project):
    pid = fresh_project("editor")
    a = _mk_asset(as_role("editor"), pid)
    c = as_role("editor")
    r = c.put(f"/api/assets/{a['id']}", json={
        "kind": "character", "name": a["name"], "summary": "掌灯的老者",
        "consistency_prompt": "瘦高，平涂", "aliases": ["提灯人", "  ", "提灯人"],
        "tags": ["主角", "主角", "夜戏"], "scope": "project"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"] == "掌灯的老者"
    assert body["aliases"] == ["提灯人"], "别名要去空白去重"
    assert body["tags"] == ["主角", "夜戏"]
    # 详情页要摆这两个时间；schema 漏带字段时界面会显示 undefined，只有断言拦得住
    assert body["created_at"] and body["updated_at"]


def test_编辑成重名要_409(as_role, fresh_project):
    pid = fresh_project("editor")
    a = _mk_asset(as_role("editor"), pid, kind="scene")
    b = _mk_asset(as_role("editor"), pid, kind="scene")
    r = as_role("editor").put(f"/api/assets/{b['id']}",
                              json={"kind": "scene", "name": a["name"]})
    assert r.status_code == 409


def test_全局资产不能收回成项目资产(as_role, fresh_project):
    """它可能正被多个项目的镜头引用，挪进一个项目等于让其他引用悬空。"""
    pid = fresh_project("editor")
    g = _mk_asset(as_role("admin"), pid, scope="global")
    r = as_role("admin").put(f"/api/assets/{g['id']}",
                             json={"kind": g["kind"], "name": g["name"], "scope": "project"})
    assert r.status_code == 409, r.text
    assert "悬空" in r.json()["detail"]


def test_项目资产可以升为全局(as_role, fresh_project):
    pid = fresh_project("admin")
    a = _mk_asset(as_role("admin"), pid)
    r = as_role("admin").put(f"/api/assets/{a['id']}",
                             json={"kind": a["kind"], "name": a["name"], "scope": "global"})
    assert r.status_code == 200, r.text
    assert r.json()["project_id"] is None


# ---------------------------------------------------------------- 封面
def test_设封面是把那张图挪到第一位(as_role, fresh_project):
    from config import FILES_DIR
    pid = fresh_project("editor")
    a = _mk_asset(as_role("editor"), pid)
    c = as_role("editor")
    paths = []
    for _ in range(2):
        r = c.post(f"/api/assets/{a['id']}/images", files={"file": ("x.png", _png(), "image/png")})
        assert r.status_code == 200, r.text
        paths.append(r.json()["ref_images"][-1])
    assert c.get(f"/api/assets/{a['id']}").json()["ref_images"] == paths

    r = c.put(f"/api/assets/{a['id']}/cover", json={"path": paths[1]})
    assert r.status_code == 200, r.text
    assert r.json()["ref_images"] == [paths[1], paths[0]], "封面＝数组第一位"
    # 再设一次同一张不该变
    again = c.put(f"/api/assets/{a['id']}/cover", json={"path": paths[1]})
    assert again.json()["ref_images"] == [paths[1], paths[0]]

    bad = c.put(f"/api/assets/{a['id']}/cover", json={"path": "9999/不存在.png"})
    assert bad.status_code == 404
    assert (FILES_DIR / paths[0]).is_file() and (FILES_DIR / paths[1]).is_file(), "文件不该被动过"


# ---------------------------------------------------------------- 引用保护与反查
def test_被镜头引用就不给删(as_role, fresh_project):
    pid = fresh_project("editor")
    a = _mk_asset(as_role("editor"), pid)
    c = as_role("editor")
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "第 1 集"}).json()["id"]
    sid = c.post(f"/api/episodes/{eid}/shots",
                 json={"summary": "开场", "asset_ids": [a["id"]]}).json()["id"]

    shots = c.get(f"/api/assets/{a['id']}/shots").json()
    assert [s["shot_id"] for s in shots] == [sid]
    assert shots[0]["project_name"] and shots[0]["episode_title"] == "第 1 集"
    # 列表里那个"关联 N 镜"必须是同一个数，不能两处各算一遍
    listed = c.get(f"/api/projects/{pid}/assets").json()
    assert next(x for x in listed if x["id"] == a["id"])["ref_shot_count"] == 1

    r = c.request("DELETE", f"/api/assets/{a['id']}")
    assert r.status_code == 409, "被引用就不给删"
    assert "1 条镜头" in r.json()["detail"]

    assert c.request("DELETE", f"/api/shots/{sid}").status_code == 204
    assert c.request("DELETE", f"/api/assets/{a['id']}").status_code == 204


def test_引用清单只含看得见的项目(as_role, fresh_project):
    """跨项目反查不能把别人的镜头列出来——不可见就是不存在（01-2.2-R1）。"""
    mine = fresh_project("editor")
    theirs = fresh_project("admin")
    a = _mk_asset(as_role("editor"), mine)
    c = as_role("editor")
    eid = c.post(f"/api/projects/{mine}/episodes", json={"title": "我的集"}).json()["id"]
    c.post(f"/api/episodes/{eid}/shots", json={"summary": "镜", "asset_ids": [a["id"]]})

    admin = as_role("admin")
    teid = admin.post(f"/api/projects/{theirs}/episodes", json={"title": "别人的集"}).json()["id"]
    # 这条要建成全局资产：项目资产 editor 连读都读不到（404），
    # 那就测不到"读得到资产、但要过滤掉看不见的引用"这一层
    aid = _mk_asset(admin, theirs, scope="global")["id"]
    admin.post(f"/api/episodes/{teid}/shots", json={"summary": "镜", "asset_ids": [aid]})

    # editor 看不见 theirs 项目 ⇒ 那条引用不该出现在任何清单里
    assert [s["project_id"] for s in c.get(f"/api/assets/{aid}/shots").json()] == []
    # admin 两边都看得见（管理员对全部项目放行）
    assert len(admin.get(f"/api/assets/{a['id']}/shots").json()) == 1


def test_删资产只清它自己登记过的图(as_role, fresh_project, delete_guard):
    from config import FILES_DIR
    pid = fresh_project("editor")
    a = _mk_asset(as_role("editor"), pid)
    c = as_role("editor")
    r = c.post(f"/api/assets/{a['id']}/images", files={"file": ("x.png", _png(), "image/png")})
    rel = r.json()["ref_images"][0]
    target = FILES_DIR / rel
    assert target.is_file()
    # 同目录下塞一个不属于该资产的文件：删资产不能把它带走
    sibling = target.parent / "不属于这里.txt"
    sibling.write_text("keep me")
    assert c.request("DELETE", f"/api/assets/{a['id']}").status_code == 204
    assert not target.exists(), "登记过的图应删掉"
    assert sibling.exists(), "没登记的图不是本平台资产，不该动"
    assert (FILES_DIR / str(a["id"])).is_dir(), "目录里还有别的东西就不该收掉目录"
    sibling.unlink()
    (FILES_DIR / str(a["id"])).rmdir()


def test_列表的引用数不区分数字与字符串写法(as_role, fresh_project):
    """`_SELECT` 从相关子查询换成派生表 LEFT JOIN 时的**语义钉**。

    2026-11-04 换写法时被比对脚本打回来过一次：直接 `GROUP BY j.value` 会把
    镜头里的 `asset_ids='["12"]'`（字符串）与 `'[12]'`（数字）分成两组，
    LEFT JOIN 于是让一行资产匹配两遍——列表行数从 600 变 970、"关联 N 镜"还少算。
    原来那句 `j.value = a.id` 靠 a.id 的 INTEGER 亲和把两种写法并成一个数。
    这条用例就是把"两种写法算同一个资产、且不重复出行"钉死，
    顺带钉住标签顺序（原来靠 (asset_id, tag) 主键扫出来，聚合后必须显式 ORDER BY）。
    """
    pid = fresh_project("editor")
    c = as_role("editor")
    a = _mk_asset(c, pid, tags=["灯", "A类", "夜戏"])
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "第 1 集"}).json()["id"]
    c.post(f"/api/episodes/{eid}/shots", json={"summary": "数字写法", "asset_ids": [a["id"]]})

    with get_conn() as conn:                    # 字符串写法只能直接写库：接口会转成 int
        conn.execute("""INSERT INTO shot (episode_id, seq, summary, prompt, duration,
                                          asset_ids, variant_ids)
                        VALUES (?,?,'字符串写法','',3.0,?,'[]')""",
                     (eid, 2, f'["{a["id"]}"]'))
        conn.execute("""INSERT INTO shot (episode_id, seq, summary, prompt, duration,
                                          asset_ids, variant_ids)
                        VALUES (?,?,'坏 JSON','',3.0,?,'[]')""", (eid, 3, "not json"))

    rows = c.get(f"/api/projects/{pid}/assets").json()
    # 按 id 取，不假设列表里只有这一条：同文件里别的用例会往全局池里建资产，
    # 断言"整个列表只有一行"会变成"看谁先跑"的假失败
    mine = [r for r in rows if r["id"] == a["id"]]
    assert len(mine) == 1, f"LEFT JOIN 把这条资产配成了多行：{len(mine)} 行"
    hit = mine[0]
    assert hit["ref_shot_count"] == 2, f"两种写法要算成同一个数，实得 {hit['ref_shot_count']}"
    assert hit["tags"] == ["A类", "夜戏", "灯"], f"标签顺序变了：{hit['tags']}"


def test_reference_image_purposes_are_scoped_and_follow_the_file(as_role, fresh_project):
    pid = fresh_project("editor")
    client = as_role("editor")
    asset_id = _mk_asset(client, pid)["id"]
    other_id = _mk_asset(client, pid)["id"]
    base = f"/api/assets/{asset_id}"
    files = {"file": ("ref.png", _png(), "image/png")}
    uploaded = client.post(f"{base}/images", files=files)
    assert uploaded.status_code == 200, uploaded.text
    path = uploaded.json()["ref_images"][0]
    assert uploaded.json()["image_purposes"] == {}
    variant = client.post(f"{base}/variants", json={"variant_type": "outfit", "name": "雨衣"})
    assert variant.status_code == 201, variant.text
    vid = variant.json()["id"]
    variant_url = f"/api/asset-variants/{vid}/images"
    variant_upload = client.post(variant_url, files=files)
    assert variant_upload.status_code == 200, variant_upload.text
    variant_path = variant_upload.json()["ref_images"][0]

    purpose = {"path": variant_path, "variant_id": vid, "purpose": " 侧脸 "}
    assert client.put(f"/api/assets/{other_id}/image-purpose", json=purpose).status_code == 404
    assert client.put(f"{base}/image-purpose", json={**purpose, "path": path}).status_code == 404
    assert client.put(f"{base}/image-purpose", json=purpose).status_code == 204
    assert client.put(f"{base}/image-purpose", json={"path": path, "purpose": "正脸"}).status_code == 204
    assert client.get(base).json()["image_purposes"] == {path: "正脸"}
    assert client.get(f"{base}/variants").json()[0]["image_purposes"] == {variant_path: "侧脸"}

    cleared = client.put(f"{base}/image-purpose", json={**purpose, "purpose": ""})
    assert cleared.status_code == 204
    assert client.get(f"{base}/variants").json()[0]["image_purposes"] == {}
    removed = client.delete(f"{base}/images", params={"path": path})
    assert removed.status_code == 200
    assert removed.json()["image_purposes"] == {}
    with get_conn() as conn:
        assert conn.execute("SELECT image_purposes FROM asset WHERE id = ?", (asset_id,)).fetchone()[0] == "{}"


def test_asset_preparation_lists_only_referenced_assets_and_variants(as_role, fresh_project):
    pid = fresh_project("editor")
    client = as_role("editor")
    actor = _mk_asset(client, pid)
    scene = _mk_asset(client, pid, kind="scene")
    _mk_asset(client, pid)
    variant = client.post(f"/api/assets/{actor['id']}/variants",
                          json={"variant_type": "outfit", "name": "雨衣"}).json()
    episode = client.post(f"/api/projects/{pid}/episodes", json={"title": "雨夜"}).json()
    path = f"/api/episodes/{episode['id']}"
    shot = client.post(f"{path}/shots", json={"summary": "进站", "asset_ids": [scene["id"]],
                                             "variant_ids": [variant["id"]]})
    assert shot.status_code == 201, shot.text
    data = client.get(f"{path}/asset-preparation")
    assert data.status_code == 200, data.text
    out = data.json()
    assert {row["id"] for row in out["assets"]} == {actor["id"], scene["id"]}
    assert out["variants"] == [{"id": variant["id"], "asset_id": actor["id"],
                                "name": "雨衣", "image_count": 0}]
    assert out["shots"] == [{key: shot.json()[key] for key in ("id", "seq", "asset_ids", "variant_ids")}]


def test_episode_asset_presets_and_shots_migrate_before_deleting_variant(as_role, fresh_project, monkeypatch):
    from repositories.content import shots

    client = as_role("editor")
    pid = fresh_project("editor")
    aid = _mk_asset(client, pid)["id"]
    episode = client.post(f"/api/projects/{pid}/episodes", json={"title": "夜戏"}).json()
    url = f"/api/episodes/{episode['id']}/asset-presets"
    assert client.get(url).json() == []
    variant = client.post(f"/api/assets/{aid}/variants",
                          json={"variant_type": "outfit", "name": "雨衣"}).json()
    body = {"name": " 雨夜车站 ", "variant_ids": [variant["id"]]}
    assert client.post(url, json={**body, "asset_ids": [999999]}).status_code == 422
    assert client.post(url, json=body).status_code == 204
    assert client.post(url, json=body).status_code == 409
    assert client.get(url).json() == [{"name": "雨夜车站", "asset_ids": [aid],
                                      "variant_ids": [variant["id"]], "missing": 0}]
    old = variant["id"]
    target = client.post(f"/api/assets/{aid}/variants",
                         json={"variant_type": "outfit", "name": "冬衣"}).json()["id"]
    variant_url = f"/api/asset-variants/{old}"
    path = client.post(f"{variant_url}/images", files={"file": ("old.png", _png(), "image/png")}).json()["ref_images"][0]
    requirement = {"asset_id": aid, "variant_id": old, "purpose": "湿布料"}
    shot = shots.create(episode["id"], "雨夜镜头", "", 3, [aid], [old, target],
                        first_frame_image=f"/files/{path}", reference_requirements=[requirement])
    assert client.delete(variant_url).status_code == 409
    assert as_role("outsider").get(f"{variant_url}/impact").status_code == 404
    impact = client.get(f"{variant_url}/impact").json()
    assert impact["shots"][0]["frames"] == ["first_frame_image"]
    assert impact["presets"][0]["name"] == "雨夜车站"
    assert client.delete(variant_url, params={"replacement_id": target, "seen_impact": "old"}).status_code == 409
    assert client.delete(variant_url, params={"replacement_id": old, "seen_impact": impact["version"]}).status_code == 422
    # 在分镜和预设都已经更新后注入故障，复核同一影响版本仍可重试。
    from repositories import variant_references
    save_presets = variant_references.update_presets

    def fail_after_write(*args):
        save_presets(*args)
        raise RuntimeError("injected preset failure")

    with monkeypatch.context() as patch:
        patch.setattr(variant_references, "update_presets", fail_after_write)
        with pytest.raises(RuntimeError, match="injected preset failure"):
            client.delete(variant_url, params={"replacement_id": target, "seen_impact": impact["version"]})
    assert client.get(f"{variant_url}/impact").json() == impact
    assert json.loads(shots.get(shot["id"])["variant_ids"]) == [old, target]
    assert client.get(url).json()[0]["variant_ids"] == [old]
    assert client.get(f"/files/{path}").content == _png()
    assert client.delete(variant_url, params={"replacement_id": target, "seen_impact": impact["version"]}).status_code == 204
    current = shots.get(shot["id"])
    assert json.loads(current["variant_ids"]) == [target]
    assert json.loads(current["reference_requirements"]) == [{**requirement, "variant_id": target}]
    assert current["first_frame_image"] == f"/files/{path}"
    assert client.get(f"/files/{path}").content == _png()
    assert client.get(url).json() == [{"name": "雨夜车站", "asset_ids": [aid],
                                      "variant_ids": [target], "missing": 0}]
    assert client.delete(url, params={"name": "雨夜车站"}).status_code == 204
    assert client.get(url).json() == []


def test_preparation_checks_purpose_on_the_selected_image_group(as_role, fresh_project):
    client = as_role("editor")
    pid = fresh_project("editor")
    aid = _mk_asset(client, pid)["id"]
    asset = f"/api/assets/{aid}"
    first = client.post(f"{asset}/variants", json={"variant_type": "outfit", "name": "雨衣"}).json()["id"]
    second = client.post(f"{asset}/variants", json={"variant_type": "outfit", "name": "便服"}).json()["id"]
    eid = client.post(f"/api/projects/{pid}/episodes", json={"title": "第 1 集"}).json()["id"]
    episode = f"/api/episodes/{eid}"
    files = {"file": ("ref.png", _png(), "image/png")}
    for variant_id in (None, first, second):
        upload_url = f"{asset}/images" if variant_id is None else f"/api/asset-variants/{variant_id}/images"
        upload = client.post(upload_url, files=files)
        assert upload.status_code == 200, upload.text
        image_path = upload.json()["ref_images"][0]
        purpose = "正脸" if variant_id == first else "SＩＤＥ"
        assert client.put(f"{asset}/image-purpose", json={
            "path": image_path, "variant_id": variant_id, "purpose": purpose,
        }).status_code == 204
        if variant_id == first:
            first_path = image_path

    requirement = {"asset_id": aid, "variant_id": first, "purpose": " side "}
    body = {"summary": "人物转身", "asset_ids": [aid], "variant_ids": [first]}
    invalid = client.post(f"{episode}/shots", json={
        **body, "reference_requirements": [{**requirement, "variant_id": second}],
    })
    assert invalid.status_code == 422

    created = client.post(f"{episode}/shots", json={
        **body, "reference_requirements": [requirement, {**requirement, "purpose": "ＳＩＤＥ"}],
    })
    assert created.status_code == 201, created.text
    saved = {**requirement, "purpose": "side"}
    assert created.json()["reference_requirements"] == [saved]
    sid = created.json()["id"]
    prep = f"{episode}/asset-preparation"
    missing = {"seq": 1, "purpose_key": "side", **saved}
    out = client.get(prep).json()
    assert out["variants"][0]["image_count"] == 1
    assert out["missing_purposes"] == [missing]

    assert client.put(f"{asset}/image-purpose", json={
        "path": first_path, "variant_id": first, "purpose": " ＳＩＤＥ ",
    }).status_code == 204
    assert client.get(prep).json()["missing_purposes"] == []

    persisted = client.put(f"/api/shots/{sid}", json={**body, "summary": "只改描述"})
    assert persisted.status_code == 200 and persisted.json()["reference_requirements"] == [saved]
    pruned = client.put(f"/api/shots/{sid}", json={**body, "variant_ids": [second]})
    assert pruned.status_code == 200 and pruned.json()["reference_requirements"] == []


def test_不可见项目引用全局资产时删除仍被409拦截且不泄露项目名(as_role):
    """P0-1 回归：即使调用方看不到某些项目的镜头引用（传入 refs=[]），
    delete_asset 仍必须在事务内查全量引用并返回通用 409，绝不删掉全局资产或泄露项目名。
    """
    import pytest
    from services import asset_media
    from services.content_operations import ContentOperationError

    c = as_role("admin")
    secret_project_name = "绝密未授权项目XYZ"
    pid = c.post("/api/projects", json={"name": secret_project_name}).json()["id"]
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "E1"}).json()["id"]
    aid = c.post(
        f"/api/projects/{pid}/assets",
        json={"kind": "character", "name": "全局角色防误删", "scope": "global"},
    ).json()["id"]
    assert c.post(
        f"/api/episodes/{eid}/shots",
        json={"summary": "引用全局角色", "asset_ids": [aid]},
    ).status_code == 201

    with pytest.raises(ContentOperationError) as exc_info:
        asset_media.delete_asset(aid, [])
    assert exc_info.value.status_code == 409
    assert secret_project_name not in exc_info.value.detail
    assert c.get(f"/api/assets/{aid}").status_code == 200


def test_character_appearance_attrs_persist_and_clean(as_role, fresh_project):
    pid = fresh_project("editor")
    with as_role("editor") as c:
        created = c.post(f"/api/projects/{pid}/assets", json={
            "kind": "character",
            "name": "云烬岚",
            "consistency_prompt": "鹅蛋脸；素银小莲冠",
            "appearance_attrs": {
                "face_shape": "  鹅蛋脸，下颌收敛  ",
                "hair_accessory": "素银小莲冠",
                "unknown_key": "应被过滤",
                "outfit": "   ",
            },
        })
        assert created.status_code == 201, created.text
        asset = created.json()
        assert asset["appearance_attrs"] == {
            "face_shape": "鹅蛋脸，下颌收敛",
            "hair_accessory": "素银小莲冠",
        }

        fetched = c.get(f"/api/assets/{asset['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["appearance_attrs"] == asset["appearance_attrs"]

        updated = c.put(f"/api/assets/{asset['id']}", json={
            "kind": "character",
            "name": "云烬岚",
            "consistency_prompt": "鹅蛋脸；金丝玉步摇",
            "appearance_attrs": {
                "face_shape": "鹅蛋脸",
                "hair_accessory": "金丝玉步摇",
            },
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["appearance_attrs"] == {
            "face_shape": "鹅蛋脸",
            "hair_accessory": "金丝玉步摇",
        }


def test_import_inbox_images(client, as_role, fresh_project, tmp_path, monkeypatch):
    import db
    from services import asset_media

    inbox = tmp_path / "inbox"
    monkeypatch.setattr(asset_media, "INBOX_DIR", inbox)

    pid = fresh_project("editor")
    other_pid = fresh_project("admin")
    assert client.post(f"/api/projects/{pid}/assets/import-inbox").status_code == 401
    with as_role("viewer") as v:
        assert v.post(f"/api/projects/{pid}/assets/import-inbox").status_code == 403

    with as_role("editor") as ed:
        aid = _mk_asset(ed, pid, name="苏怀瑾")["id"]
    with as_role("admin") as adm:
        other_aid = _mk_asset(adm, other_pid, name="外项目角色")["id"]

    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / f"{aid}_front.png").write_bytes(_png())
    (inbox / f"{aid}_turnaround.png").write_bytes(_png())
    (inbox / f"{other_aid}_front.png").write_bytes(_png())
    (inbox / "bad_name.png").write_bytes(_png())

    with as_role("editor") as ed:
        res = ed.post(f"/api/projects/{pid}/assets/import-inbox")
        assert res.status_code == 200, res.text
        data = res.json()
        assert len(data["imported"]) == 2
        assert {item["slot"] for item in data["imported"]} == {"front", "turnaround"}
        skipped_files = {item["file"] for item in data["skipped"]}
        assert skipped_files == {f"{other_aid}_front.png", "bad_name.png"}

        # 导入成功的文件已从收件箱移除，跳过的文件保留在原位
        assert not (inbox / f"{aid}_front.png").exists()
        assert not (inbox / f"{aid}_turnaround.png").exists()
        assert (inbox / f"{other_aid}_front.png").exists()
        assert (inbox / "bad_name.png").exists()

        asset_out = ed.get(f"/api/assets/{aid}").json()
        assert len(asset_out["ref_images"]) == 2
        assert set(asset_out["image_purposes"].values()) == {"封面定妆", "三视图"}
        old_front = next(p for p, lbl in asset_out["image_purposes"].items() if lbl == "封面定妆")
        assert (asset_media.FILES_DIR / old_front).is_file()

        # 同槽位再次导入新图时，旧图记录与磁盘文件会被自动清理
        (inbox / f"{aid}_front.png").write_bytes(_png())
        res2 = ed.post(f"/api/projects/{pid}/assets/import-inbox")
        assert res2.status_code == 200, res2.text
        assert len(res2.json()["imported"]) == 1
        asset_out2 = ed.get(f"/api/assets/{aid}").json()
        assert len(asset_out2["ref_images"]) == 2
        assert old_front not in asset_out2["ref_images"]
        assert not (asset_media.FILES_DIR / old_front).exists()

        # 场景与道具复用同一套文件名后缀，入库时按资产类型自动映射各自槽位名称
        scene_id = _mk_asset(ed, pid, kind="scene", name="雨夜古渡口")["id"]
        prop_id = _mk_asset(ed, pid, kind="prop", name="青铜铃")["id"]
        (inbox / f"{scene_id}_front.png").write_bytes(_png())
        (inbox / f"{scene_id}_turnaround.png").write_bytes(_png())
        (inbox / f"{scene_id}_closeup.png").write_bytes(_png())
        (inbox / f"{scene_id}_back.png").write_bytes(_png())
        (inbox / f"{prop_id}_front.png").write_bytes(_png())
        (inbox / f"{prop_id}_EXTRA.PNG").write_bytes(_png())
        (inbox / f"{prop_id}.png").write_bytes(_png())
        statements = []
        connect = db._connect

        def traced_connect():
            conn = connect()
            conn.set_trace_callback(statements.append)
            return conn

        with monkeypatch.context() as patch:
            patch.setattr(db, "_connect", traced_connect)
            res3 = ed.post(f"/api/projects/{pid}/assets/import-inbox")
        assert res3.status_code == 200, res3.text
        assert not any("json_each(s.asset_ids)" in sql or "json_group_array(tag" in sql for sql in statements)
        imported3 = res3.json()["imported"]
        assert {item["purpose"] for item in imported3 if item["asset_id"] == scene_id} == {
            "全景定调", "机位结构", "光影时段", "材质细节",
        }
        assert {item["slot"]: item["purpose"] for item in imported3 if item["asset_id"] == prop_id} == {
            "front": "正面全貌", "extra": None, None: None,
        }
        scene_out = ed.get(f"/api/assets/{scene_id}").json()
        assert set(scene_out["image_purposes"].values()) == {"全景定调", "机位结构", "光影时段", "材质细节"}
        prop_out = ed.get(f"/api/assets/{prop_id}").json()
        assert list(prop_out["image_purposes"].values()) == ["正面全貌"]
        assert len(prop_out["ref_images"]) == 3


def test_inbox_skips_damaged_reference_records_and_continues(as_role, fresh_project, tmp_path, monkeypatch):
    from services import asset_media

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setattr(asset_media, "INBOX_DIR", inbox)
    pid = fresh_project("editor")
    with as_role("editor") as editor:
        broken_purpose = _mk_asset(editor, pid)["id"]
        broken_paths = _mk_asset(editor, pid)["id"]
        good = _mk_asset(editor, pid)["id"]
        with get_conn() as conn:
            conn.execute("UPDATE asset SET image_purposes = 'null' WHERE id = ?", (broken_purpose,))
            conn.execute("UPDATE asset SET ref_images = '{}' WHERE id = ?", (broken_paths,))
        bad_files = [f"{broken_purpose:020d}_front.png", f"{broken_paths:020d}_extra.png"]
        for filename in [*bad_files, f"{good:020d}_front.png"]:
            (inbox / filename).write_bytes(_png())

        try:
            response = editor.post(f"/api/projects/{pid}/assets/import-inbox")
            assert response.status_code == 200, response.text
            data = response.json()
            assert [item["asset_id"] for item in data["imported"]] == [good]
            assert {item["file"]: item["reason"] for item in data["skipped"]} == {
                bad_files[0]: "参考图用途须为对象，源文件仍保留",
                bad_files[1]: "参考图清单须为数组，源文件仍保留",
            }
            assert sorted(path.name for path in inbox.iterdir()) == bad_files
            for asset_id in (broken_purpose, broken_paths):
                assert not list((asset_media.FILES_DIR / str(asset_id)).glob("*"))
            with get_conn() as conn:
                assert conn.execute("SELECT image_purposes FROM asset WHERE id = ?", (broken_purpose,)).fetchone()[0] == "null"
                assert conn.execute("SELECT ref_images FROM asset WHERE id = ?", (broken_paths,)).fetchone()[0] == "{}"
        finally:
            # 恢复器按全库引用判定能否删文件，共享测试库不能留下这一场故障的坏记录。
            with get_conn() as conn:
                conn.execute("UPDATE asset SET image_purposes = '{}' WHERE id = ?", (broken_purpose,))
                conn.execute("UPDATE asset SET ref_images = '[]' WHERE id = ?", (broken_paths,))


def test_inbox_replacement_remains_imported_if_old_file_cannot_be_deleted(as_role, fresh_project, tmp_path, monkeypatch):
    from pathlib import Path

    from services import asset_media

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    monkeypatch.setattr(asset_media, "INBOX_DIR", inbox)
    client = as_role("editor")
    project_id = fresh_project("editor")
    asset_id = _mk_asset(client, project_id)["id"]
    source = inbox / f"{asset_id}_front.png"
    endpoint = f"/api/projects/{project_id}/assets/import-inbox"
    source.write_bytes(_png())
    initial = client.post(endpoint)
    assert initial.status_code == 200, initial.text
    old_path = initial.json()["imported"][0]["path"]
    old_name = Path(old_path).name
    unlink = asset_media.os.unlink

    def fail_old_unlink(path, *, dir_fd=None):
        if Path(path).name == old_name:
            raise PermissionError("unavailable stale file")
        return unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(asset_media.os, "unlink", fail_old_unlink)
    source.write_bytes(_png())
    response = client.post(endpoint)
    assert response.status_code == 200, response.text
    imported = response.json()["imported"]
    assert len(imported) == 1 and response.json()["skipped"] == []
    registered = client.get(f"/api/assets/{asset_id}").json()
    assert registered["ref_images"] == [imported[0]["path"]]
    assert registered["image_purposes"] == {imported[0]["path"]: "封面定妆"}
    assert (asset_media.FILES_DIR / old_path).is_file()
    assert not source.exists()
    assert client.post(endpoint).json()["imported"] == []


