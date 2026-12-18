"""Tests for random character asset drafting endpoint."""
from __future__ import annotations

import json
import ssl
from urllib.error import URLError

import pytest


def test_random_character_auth_guards(client, as_role, seeded):
    pid = seeded["project_id"]
    r = client.post(f"/api/projects/{pid}/assets/random-character", json={})
    assert r.status_code == 401

    with as_role("outsider") as c:
        r2 = c.post(f"/api/projects/{pid}/assets/random-character", json={})
        assert r2.status_code == 404


def test_random_character_returns_structured_profile(as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    sample = {
        "name": "星野澪",
        "summary": "表面冷淡的星舰机械师，其实暗地里在修补一台会讲笑话的老式猫形无人机。",
        "tags": ["科幻", "机械师", "异瞳", "外冷内热"],
        "aliases": ["澪姐", "猫耳技师"],
        "consistency_prompt": "日系二次元厚涂画风，银白齐肩短发，左金右蓝异色瞳，深蓝高领工装夹克配金色拉链，机械猫耳发箍，全身三视图比例一致。",
        "image_prompt_en": "anime style, cel shading, silver bob hair, heterochromia gold left eye blue right eye, navy high-collar jacket with gold zipper, mechanical cat ear headband",
    }
    monkeypatch.setattr(
        asset_random, "_run_ollama",
        lambda instruction, model, deadline: (json.dumps(sample, ensure_ascii=False), "qwen3:8b"),
    )
    with as_role("editor") as c:
        r = c.post(f"/api/projects/{pid}/assets/random-character", json={"theme": "星舰机械师"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["name"] == "星野澪"
        assert body["provider"] == "ollama"
        assert body["model"] == "qwen3:8b"
        assert body["tags"] == ["科幻", "机械师", "异瞳", "外冷内热"]
        assert body["aliases"] == ["澪姐", "猫耳技师"]
        assert "三视图" in body["consistency_prompt"]
        assert "silver bob hair" in body["image_prompt_en"]


@pytest.mark.parametrize(("genre", "seed", "guidance"), [
    ("xianxia", "云海剑宗", "禁止现代西装或赛博夹克"),
    ("guofeng_wuxia", "江南水寨", "汉服、江湖劲装、发簪、披风"),
    ("anime_fantasy", "浮岛魔法学院", "精致日系轮廓"),
    ("urban_romance", "雨夜都市", "东亚都市美型骨相"),
    ("cyberpunk", "霓虹地下街", "机械义体和带霓虹冷光的接口"),
    ("apocalypse", "风蚀废土", "战术装备、做旧护具"),
    ("western_fantasy", "北境石堡", "立体欧美骨相"),
    ("cute_comedy", "社区烘焙坊", "允许偏Q萌大眼比例"),
])
def test_seed_hint_uses_genre_seeds_and_guidance(genre, seed, guidance, monkeypatch):
    from services import asset_random

    monkeypatch.setattr(asset_random.secrets, "choice", lambda pool: pool[0])
    hint = asset_random._seed_hint("", ["已有角色"], art_style="3d", genre_style=genre)

    assert f"创作灵感种子：{seed} · " in hint
    assert f"本项目题材锁定为【{genre}】" in hint
    assert guidance in hint
    assert "3D 国漫 CG 渲染" in hint
    assert "避免与已有角色重名：已有角色" in hint
    assert "项目风格备注：" not in hint
    if genre == "cute_comedy":
        assert "默认使用成年写实头身比例" not in hint
    else:
        assert "默认使用成年写实头身比例" in hint


def test_random_character_passes_saved_genre_and_notes_to_model(as_role, monkeypatch):
    from services import asset_random

    instructions = []

    def fake_ollama(instruction, model, deadline):
        instructions.append(instruction)
        return '{"name": "青岚", "consistency_prompt": "东亚清雅骨相，灰蓝道袍，青玉发冠"}', "qwen3:8b"

    monkeypatch.setattr(asset_random, "_run_ollama", fake_ollama)
    with as_role("editor") as c:
        created = c.post("/api/projects", json={
            "name": "云海剑宗",
            "art_style": "3d",
            "genre_style": "xianxia",
            "style_notes": "灰蓝色调，偏窄脸型",
        })
        assert created.status_code == 201, created.text
        pid = created.json()["id"]
        response = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"theme": "雨夜剑客", "execution_mode": "local"},
        )

    assert response.status_code == 200, response.text
    [hint] = instructions
    assert "3D 国漫 CG 渲染" in hint
    assert "本项目题材锁定为【xianxia】" in hint
    assert "东亚清雅美型骨相" in hint
    assert "东亚清雅美型骨相" in hint
    assert "项目风格备注：灰蓝色调，偏窄脸型" in hint
    assert "创作灵感种子：雨夜剑客" in hint


def test_random_character_rejects_empty_required_fields(as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    monkeypatch.setattr(
        asset_random, "_run_ollama",
        lambda instruction, model, deadline: ('{"name": "", "summary": "x"}', "qwen3:8b"),
    )
    with as_role("editor") as c:
        r = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"execution_mode": "local", "provider_code": "ollama"},
        )
        assert r.status_code == 502


def test_random_character_timeout_message_is_contextual(as_role, seeded, monkeypatch):
    from services import asset_random
    from services.asset_vision_transport import _VisionError

    pid = seeded["project_id"]

    def _slow_ollama(instruction, model, deadline):
        raise _VisionError(504, "Ollama推理超时，请减少参考图或更换通道")

    monkeypatch.setattr(asset_random, "_run_ollama", _slow_ollama)
    with as_role("editor") as c:
        r = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"execution_mode": "local", "provider_code": "ollama"},
        )
        assert r.status_code == 504
        detail = r.json()["detail"]
        assert "生成角色人设超时" in detail
        assert "本地模型首次加载可能较慢" in detail
        assert "参考图" not in detail


@pytest.mark.parametrize(("provider", "error"), [
    ("gemini", None),
    ("deepseek", URLError(TimeoutError())),
    ("chatgpt", URLError(ssl.SSLError("The handshake operation timed out"))),
    ("deepseek", ssl.SSLError("The read operation timed out")),
])
def test_random_character_cloud_timeout_suggests_faster_models(as_role, seeded, monkeypatch, provider, error):
    from urllib.error import HTTPError

    from services import asset_random
    from services.asset_vision_transport import safenet

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    monkeypatch.setattr(asset_random.chatgpt_plan, "access_token", lambda *args, **kwargs: "test-token")
    monkeypatch.setattr(safenet, "check_url", lambda url: url)

    calls = []

    def slow_provider(req, *, timeout):
        calls.append(req.get_method())
        if provider == "gemini":
            assert timeout == 75
            body = json.loads(req.data)
            assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
            raise HTTPError(req.full_url, 504, "Gateway Timeout", {}, None)
        raise error

    monkeypatch.setattr(safenet, "safe_urlopen", slow_provider)
    payload = {"execution_mode": "cloud", "provider_code": provider}
    if provider == "gemini":
        payload["model_code"] = "gemini-3.8-flash"
    pid = seeded["project_id"]
    with as_role("editor") as c:
        response = c.post(f"/api/projects/{pid}/assets/random-character", json=payload)

    assert response.status_code == 504
    assert calls == ["POST"]
    detail = response.json()["detail"]
    assert "云端模型" in detail and provider in detail
    assert "本地模型首次加载可能较慢" not in detail
    assert "参考图" not in detail
    assert all(model in detail for model in ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3-flash-preview"))


def test_random_character_auto_starts_local_ollama_for_loopback_manager(as_role, seeded, monkeypatch):
    import engine_launch
    from services import asset_random
    from services.asset_vision_transport import _VisionError

    pid = seeded["project_id"]
    sample = {
        "name": "白露",
        "summary": "在蒸汽工坊里给机械鸟调音的少女学徒。",
        "tags": ["蒸汽朋克", "学徒", "工坊"],
        "aliases": ["小露"],
        "consistency_prompt": "精致赛璐璐画风，浅茶色双麻花辫，琥珀色大眼睛，米白泡泡袖衬衫配棕色皮质背带围裙，全身比例一致。",
    }
    state = {"running": False, "launched": 0}

    monkeypatch.setattr(engine_launch, "LOOPBACK", frozenset({"testclient", "127.0.0.1"}))
    monkeypatch.setattr(
        asset_random.engine_instances, "instances",
        lambda: [{"engine_code": "ollama", "enabled": 1, "endpoint": "http://127.0.0.1:11434"}],
    )

    def _fake_launch(code, endpoint):
        assert code == "ollama"
        assert endpoint == "http://127.0.0.1:11434"
        state["launched"] += 1
        state["running"] = True
        return engine_launch.LaunchResult(True, "ollama", True, True, "已启动 ollama serve")

    def _fake_request(url, **kwargs):
        if url.endswith("/api/tags"):
            if not state["running"]:
                raise _VisionError(503, "Ollama无法连接", unavailable=True)
            return {"models": [{"name": "qwen3:8b"}]}
        if url.endswith("/api/chat"):
            return {"message": {"content": json.dumps(sample, ensure_ascii=False)}}
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(engine_launch, "launch", _fake_launch)
    monkeypatch.setattr(asset_random, "_request", _fake_request)

    with as_role("admin") as c:
        r = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"execution_mode": "local", "provider_code": "ollama", "model_code": "qwen3:8b"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["name"] == "白露"
        assert body["ollama_auto_started"] is True
        assert state["launched"] == 1


def test_random_character_does_not_auto_start_ollama_for_non_manager(as_role, seeded, monkeypatch):
    import engine_launch
    from services import asset_random
    from services.asset_vision_transport import _VisionError

    pid = seeded["project_id"]
    launched = []

    monkeypatch.setattr(engine_launch, "LOOPBACK", frozenset({"testclient", "127.0.0.1"}))
    monkeypatch.setattr(
        asset_random.engine_instances, "instances",
        lambda: [{"engine_code": "ollama", "enabled": 1, "endpoint": "http://127.0.0.1:11434"}],
    )
    monkeypatch.setattr(engine_launch, "launch", lambda code, ep: launched.append((code, ep)))
    monkeypatch.setattr(
        asset_random, "_request",
        lambda url, **kwargs: (_ for _ in ()).throw(_VisionError(503, "Ollama无法连接", unavailable=True)),
    )

    with as_role("editor") as c:
        r = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"execution_mode": "local", "provider_code": "ollama"},
        )
        assert r.status_code == 503
        assert launched == []


def test_random_character_retries_once_on_malformed_json(as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    sample = {
        "name": "青岚",
        "summary": "云端修真学院的剑修助教。",
        "tags": ["仙侠", "剑修"],
        "aliases": ["岚师兄"],
        "consistency_prompt": "新中式仙侠水墨画风，墨色高马尾，青白交领剑袍，腰佩玉剑穗，全身比例一致。",
    }
    calls = {"n": 0}

    def _flaky_deepseek(instruction, model, deadline):
        calls["n"] += 1
        if calls["n"] == 1:
            return ('{"name": "青岚", "consistency_prompt": "截断了', "deepseek-chat")
        return (json.dumps(sample, ensure_ascii=False), "deepseek-chat")

    monkeypatch.setattr(asset_random, "_run_deepseek", _flaky_deepseek)
    with as_role("editor") as c:
        r = c.post(
            f"/api/projects/{pid}/assets/random-character",
            json={"execution_mode": "cloud", "provider_code": "deepseek", "model_code": "deepseek-chat"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "青岚"
        assert calls["n"] == 2


def test_显式指定ollama模型时跨实例精确查找不回退错模(monkeypatch):
    """P1-2 回归：多 Ollama 实例时，显式指定模型应跨实例精确查找，找不到时报 422 而不回退到第一个实例的默认模型。"""
    import time
    from services import asset_random
    from services.asset_vision_transport import _VisionError

    instances = [
        {"engine_code": "ollama", "enabled": True, "endpoint": "http://127.0.0.1:11434"},
        {"engine_code": "ollama", "enabled": True, "endpoint": "http://127.0.0.1:11435"},
    ]
    monkeypatch.setattr(asset_random.engine_instances, "instances", lambda: instances)

    def _fake_tags(url, **_kwargs):
        if "11434" in url:
            return {"models": [{"name": "llama3:latest"}]}
        return {"models": [{"name": "qwen2.5:14b"}]}

    monkeypatch.setattr(asset_random, "_request", _fake_tags)
    ep, model = asset_random._ollama_endpoint_and_model("qwen2.5:14b", time.monotonic() + 10)
    assert ep == "http://127.0.0.1:11435" and model == "qwen2.5:14b"

    with pytest.raises(_VisionError) as ei:
        asset_random._ollama_endpoint_and_model("nonexistent:7b", time.monotonic() + 10)
    assert ei.value.status_code == 422


def test_providers_available_include_unregistered_自动暴露已配密钥的gemini与chatgpt(as_role, monkeypatch):
    """随机抽卡请求 include_unregistered=true 时，应自动暴露已配 GEMINI_API_KEY 的 Gemini 核验模型
    及已连接的 ChatGPT 套餐；不传该参数时保持既有严格口径不变。
    """
    import chatgpt_plan
    import engines
    from routers import settings as settings_router

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-123456")
    monkeypatch.setattr(chatgpt_plan, "status", lambda _uid: {"connected": True})
    monkeypatch.setattr(
        settings_router.engines,
        "probe",
        lambda *a, **kw: engines.EngineStatus(state="missing", detail="offline", values={}),
    )

    c = as_role("editor")
    strict = c.get("/api/providers/available").json()
    assert not any(o["provider"] == "chatgpt" for o in strict)

    expanded = c.get("/api/providers/available", params={"include_unregistered": "true"}).json()
    providers_found = {(o["capability"], o["backend"], o["provider"], o["model"]) for o in expanded}
    assert ("text", "cloud", "gemini", "gemini-4-hydrogen") in providers_found
    assert ("text", "cloud", "chatgpt", "gpt-6.1-terra") in providers_found


def test_provider_discovery_keeps_disabled_models_hidden(as_role, monkeypatch):
    import chatgpt_plan
    import engines
    from repositories.model_center import model_center
    from routers import settings as settings_router

    disabled = [
        model_center.create({"capability": "text", "backend": backend, "provider": provider,
                             "model_code": code, "enabled": False})
        for backend, provider, code in (("local", "ollama", "qwen-disabled:latest"),
                                        ("cloud", "chatgpt", "gpt-6.1-terra"))
    ]
    monkeypatch.setattr(chatgpt_plan, "status", lambda _uid: {"connected": True})
    monkeypatch.setattr(settings_router.engine_instances, "instances", lambda: [
        {"engine_code": "ollama", "enabled": True, "endpoint": "http://127.0.0.1:11434"},
    ])
    monkeypatch.setattr(settings_router.engines, "probe", lambda *args, **kwargs: engines.EngineStatus(
        state="ok", detail="online", values={"models": ["qwen-disabled:latest", "qwen-unregistered:latest"]},
    ))

    try:
        response = as_role("editor").get("/api/providers/available", params={"include_unregistered": True})
        assert response.status_code == 200, response.text
        options = {(row["provider"], row["model"]) for row in response.json()}
        assert ("ollama", "qwen-unregistered:latest") in options
        assert options.isdisjoint({(row["provider"], row["model_code"]) for row in disabled})
    finally:
        for row in disabled:
            model_center.delete(row["id"])


def test_项目画风锁定与互斥提示词规避(as_role):
    from repositories.projects import projects as project_repo
    from runners_pkg.image import _apply_project_art_style
    from services import asset_random

    c = as_role("admin")
    created = c.post("/api/projects", json={
        "name": "3D国漫测试项目",
        "description": "测试画风",
        "art_style": "3d",
    })
    assert created.status_code == 201, created.text
    proj = created.json()
    assert proj["art_style"] == "3d"

    hint = asset_random._seed_hint("赛博剑客", [], art_style="3d")
    assert "3D 国漫 CG 渲染" in hint and "严禁出现" in hint

    row = project_repo.get(proj["id"])
    assert row["art_style"] == "3d"
    prompt, neg = _apply_project_art_style(
        "cel-shaded flat colors, clean crisp lineart, white hair girl",
        "",
        {"project_id": proj["id"]},
    )
    assert "cel-shaded" not in prompt and "lineart" not in prompt and "white hair girl" in prompt
    assert "lineart" in neg and "cel-shaded" in neg

    updated = c.put(f"/api/projects/{proj['id']}", json={
        "name": "3D国漫测试项目",
        "description": "改回2.5D",
        "art_style": "25d",
    })
    assert updated.status_code == 200 and updated.json()["art_style"] == "25d"


def test_random_character_parses_appearance_attrs_and_composes_fallback(as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    sample = {
        "name": "沈清秋",
        "summary": "冷面剑修",
        "appearance_attrs": {
            "vibe_render": "3D 国漫 CG 渲染",
            "face_shape": "剑眉星目，轮廓分明",
            "hair_accessory": "青玉莲冠",
            "ignored": "无效键",
        },
    }
    monkeypatch.setattr(
        asset_random, "_run_ollama",
        lambda instruction, model, deadline: (json.dumps(sample, ensure_ascii=False), "qwen3:8b"),
    )
    with as_role("editor") as c:
        r = c.post(f"/api/projects/{pid}/assets/random-character", json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["appearance_attrs"] == {
            "vibe_render": "3D 国漫 CG 渲染",
            "face_shape": "剑眉星目，轮廓分明",
            "hair_accessory": "青玉莲冠",
        }
        assert "3D 国漫 CG 渲染" in body["consistency_prompt"]
        assert "青玉莲冠" in body["consistency_prompt"]


def test_reroll_character_attribute_guards_and_context(client, as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    assert client.post(
        f"/api/projects/{pid}/assets/reroll-attribute",
        json={"field": "hair_accessory"},
    ).status_code == 401

    captured = []

    def fake_ollama(instruction, model, deadline):
        captured.append(instruction)
        return json.dumps({"value": "赤金流苏步摇"}, ensure_ascii=False), "qwen3:8b"

    monkeypatch.setattr(asset_random, "_run_ollama", fake_ollama)
    with as_role("editor") as c:
        bad = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={"field": "not_a_field"})
        assert bad.status_code == 422

        ok = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={
            "field": "hair_accessory",
            "name": "云烬岚",
            "current_attrs": {
                "face_shape": "鹅蛋脸",
                "hair_accessory": "素银小莲冠",
            },
            "execution_mode": "local",
        })
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["field"] == "hair_accessory"
        assert body["value"] == "赤金流苏步摇"
        assert body["provider"] == "ollama"
        assert "鹅蛋脸" in captured[0]
        assert "素银小莲冠" in captured[0]

        male_res = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={
            "field": "hair_accessory",
            "name": "苏怀瑾",
            "current_attrs": {
                "body_age": "成年男性，约 7.5 头身清瘦修长",
                "hair_accessory": "素银小莲冠",
            },
            "execution_mode": "local",
        })
        assert male_res.status_code == 200, male_res.text
        assert "当前角色为男性" in captured[1]
        assert "严禁出现任何女性化描述" in captured[1]

        age_reroll = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={
            "field": "body_age",
            "name": "苏怀瑾",
            "current_attrs": {
                "body_age": "成年男性，约 7.5 头身清瘦修长",
                "outfit": "月白交领道袍",
            },
            "execution_mode": "local",
        })
        assert age_reroll.status_code == 200, age_reroll.text
        assert "当前角色为男性" in captured[2]


def test_scene_and_prop_random_and_reroll(client, as_role, seeded, monkeypatch):
    from services import asset_random

    scene_prompt = asset_random.compose_consistency_prompt({
        "vibe_render": "电影级 UE5 写实向",
        "space_layout": "石阶从前景通向中庭",
        "lighting_weather": "薄雾清晨，东侧斜光",
    }, kind="scene")
    assert "不同镜头下空间布局、光照与核心地标保持一致" in scene_prompt

    prop_prompt = asset_random.compose_consistency_prompt({
        "shape_scale": "掌心大小的扁圆表壳",
        "material_craft": "冲压黄铜外壳",
    }, kind="prop")
    assert "不同视角下道具比例、材质与部件位置保持一致" in prop_prompt

    captured = []

    def fake_ollama(instruction, model, deadline):
        captured.append(instruction)
        if "需要重设的唯一字段" in instruction:
            return json.dumps({"value": "夕阳斜照，暖金余晖穿过檐角"}, ensure_ascii=False), "qwen3:8b"
        if '"space_layout"' in instruction:
            return json.dumps({
                "name": "听雨轩中庭",
                "summary": "古朴木构庭院，青石铺地。",
                "tags": ["古风", "庭院", "清晨"],
                "appearance_attrs": {
                    "vibe_render": "国漫 CG 质感，幽静清冷",
                    "space_layout": "石阶连通回廊与中央水池",
                    "architecture": "宋代木构飞檐",
                    "lighting_weather": "细雨微雾，柔光漫射",
                    "palette_material": "灰青石板配深栗木柱",
                    "focal_landmarks": "水池中央立一尊青铜鹤灯",
                },
            }, ensure_ascii=False), "qwen3:8b"
        return json.dumps({
            "name": "青铜引灵盘",
            "summary": "刻有星宿纹样的古铜罗盘。",
            "tags": ["法器", "青铜", "星纹"],
            "appearance_attrs": {
                "vibe_render": "写实古风质感",
                "shape_scale": "掌心大小的八角盘体",
                "material_craft": "铸造青铜配玉石指针",
                "color_finish": "墨绿铜锈与暗金刻度",
                "wear_detail": "盘缘有轻微磕碰划痕",
                "functional_parts": "中央可旋转磁针与外圈卡扣",
            },
        }, ensure_ascii=False), "qwen3:8b"

    monkeypatch.setattr(asset_random, "_run_ollama", fake_ollama)
    pid = seeded["project_id"]
    with as_role("editor") as c:
        s_rand = c.post(f"/api/projects/{pid}/assets/random-character", json={"kind": "scene", "execution_mode": "local"})
        assert s_rand.status_code == 200, s_rand.text
        assert s_rand.json()["appearance_attrs"]["space_layout"] == "石阶连通回廊与中央水池"
        assert "空间布局" in s_rand.json()["consistency_prompt"]

        p_rand = c.post(f"/api/projects/{pid}/assets/random-character", json={"kind": "prop", "execution_mode": "local"})
        assert p_rand.status_code == 200, p_rand.text
        assert p_rand.json()["appearance_attrs"]["material_craft"] == "铸造青铜配玉石指针"
        assert "部件位置" in p_rand.json()["consistency_prompt"]

        reroll = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={
            "kind": "scene",
            "field": "lighting_weather",
            "name": "听雨轩中庭",
            "current_attrs": {"space_layout": "石阶连通回廊与中央水池"},
            "execution_mode": "local",
        })
        assert reroll.status_code == 200, reroll.text
        assert reroll.json()["value"] == "夕阳斜照，暖金余晖穿过檐角"

        bad = c.post(f"/api/projects/{pid}/assets/reroll-attribute", json={
            "kind": "scene",
            "field": "hair_accessory",
            "execution_mode": "local",
        })
        assert bad.status_code == 422


def test_refine_asset_prompt_chatgpt_and_guards(client, as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    assert client.post(f"/api/projects/{pid}/assets/refine-prompt", json={"name": "战损服"}).status_code == 401
    with as_role("viewer") as v:
        assert v.post(f"/api/projects/{pid}/assets/refine-prompt", json={"name": "战损服"}).status_code == 403

    captured = []

    def fake_chatgpt(user_id, project_id, instruction, model, deadline):
        captured.append((instruction, model))
        return json.dumps({
            "prompt": "玄色破损道袍，衣摆撕裂，肩甲微裂带灰尘痕迹",
            "image_prompt_en": (
                "dark charcoal robe with a torn lower hem, distinct layers of frayed fabric along the edge, "
                "a narrow crack across the shoulder plate, fine traces of pale dust settled in the crack, "
                "the same dark fabric and damaged armor visible from every angle, consistent placement of the tear "
                "in front and side views"
            ),
        }, ensure_ascii=False), "gpt-6.1-terra"

    monkeypatch.setattr(asset_random, "_run_chatgpt", fake_chatgpt)
    with as_role("editor") as ed:
        res = ed.post(f"/api/projects/{pid}/assets/refine-prompt", json={
            "kind": "character",
            "name": "云微宁 · 战损服",
            "draft_prompt": "形态名称：战损服\n重点变化部位：服饰",
            "execution_mode": "cloud",
            "provider_code": "chatgpt",
            "model_code": "gpt-6.1-terra",
        })
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["prompt"] == "玄色破损道袍，衣摆撕裂，肩甲微裂带灰尘痕迹"
        assert data["provider"] == "chatgpt"
        assert data["model"] == "gpt-6.1-terra"
        assert "战损服" in captured[0][0]
        assert captured[0][1] == "gpt-6.1-terra"

        scene = ed.post(f"/api/projects/{pid}/assets/refine-prompt", json={
            "kind": "scene", "name": "雨夜码头", "execution_mode": "cloud", "provider_code": "chatgpt",
        })
        assert scene.status_code == 200, scene.text
        assert "主体为环境" in captured[-1][0]
        assert "厚涂立绘" not in captured[-1][0]


@pytest.mark.parametrize(("kind", "details"), [
    ("character", ("头身比例", "脸型骨相", "眉眼轮廓", "瞳色", "分缝", "发冠发饰",
                   "内外层服装", "剪裁与布料", "左侧或右侧", "省略背景与一次性动作")),
    ("scene", ("前景", "中景", "远景", "动线", "建筑形制与时代", "表面肌理", "主光源方向",
               "天气与时段", "色温", "核心地标", "相对位置", "正向空境", "否定人物词")),
    ("prop", ("整体轮廓", "尺寸参照", "主辅材质", "工艺", "配色", "表面光洁度", "磨损刻痕",
              "功能部件", "连接位置", "孤立静物", "正向表述", "否定人物或手部")),
])
def test_asset_image_instructions(as_role, seeded, monkeypatch, kind, details):
    from services import asset_random

    # 180 词且超过 1000 字符，覆盖随机生成和润色原有的截断与拒绝边界。
    english = ", ".join(["delicate engravings follow the contours of the polished surface"] * 20)
    captured = []

    def ollama(instruction, model, deadline):
        captured.append(instruction)
        return json.dumps({
            "name": "设定", "consistency_prompt": "视觉设定", "prompt": "视觉设定",
            "image_prompt_en": english,
        }), "local-model"

    monkeypatch.setattr(asset_random, "_run_ollama", ollama)
    base = f"/api/projects/{seeded['project_id']}/assets"
    with as_role("editor") as client:
        for route, source in [
            ("random-character", {"theme": "视觉设定"}),
            ("refine-prompt", {"draft_prompt": "视觉设定"}),
            ("translate-prompt", {"consistency_prompt": "视觉设定"}),
        ]:
            response = client.post(f"{base}/{route}", json={
                "kind": kind, "execution_mode": "local", **source,
            })
            assert response.status_code == 200, response.text
            assert response.json()["image_prompt_en"] == english
            instruction = captured.pop()
            for element in ("80-180 词", "英文逗号分隔的完整自然语言描述短语", *details):
                assert element in instruction, (route, element)
            for negative in ("no characters", "no people", "no hands"):
                assert negative not in instruction.lower()


def test_character_attribute_contract_has_dimension_only_hints():
    from services.asset_random import APPEARANCE_ATTR_SPECS

    assert [(key, label) for key, label, _ in APPEARANCE_ATTR_SPECS] == [
        ("vibe_render", "画风质感与体态"), ("body_age", "年龄段与体型"),
        ("face_shape", "脸型与骨相"), ("eyes_makeup", "眉眼与眼妆"),
        ("hair_style", "发型与发色"), ("hair_accessory", "发饰与头饰"),
        ("outfit", "主服饰与材质"), ("accessories", "随身配饰与器物"),
    ]
    hints = "".join(hint for _, _, hint in APPEARANCE_ATTR_SPECS)
    for template in ("如：", "7.5", "鹅蛋脸", "中分", "道袍", "丹炉", "长剑"):
        assert template not in hints


@pytest.mark.parametrize("genre", ["xianxia", "guofeng_wuxia", "anime_fantasy"])
def test_character_draw_varies_all_dimensions_with_genre(genre, monkeypatch):
    from services import asset_random

    worlds, roles, outfits = asset_random._GENRE_SEEDS[genre]
    props = asset_random._PROP_SEEDS[genre]
    assert all(len(set(pool)) >= 6 for pool in (worlds, roles, outfits, props))
    draws = []
    for index in (0, -1):
        monkeypatch.setattr(asset_random.secrets, "choice", lambda pool: pool[index])
        hint = asset_random._seed_hint("", [], "2d", genre, "", "character")
        assert f"创作灵感种子：{worlds[index]} · {roles[index]}" in hint
        line = next(s for s in hint.splitlines() if s.startswith("本次随机角色视觉约束"))
        fields = dict(item.split("：") for item in line.split("）：")[1].split("；"))
        assert fields["服饰廓形"] == outfits[index]
        assert fields["特色器物"] == props[index]
        draws.append(fields)

    assert draws[0].keys() == draws[1].keys() == {
        "年龄段", "体型", "脸型与眉眼", "发色", "发型", "服饰主色", "颜值气质与记忆点", "服饰廓形", "特色器物",
    }
    assert all(draws[0][key] != draws[1][key] for key in draws[0])


@pytest.mark.parametrize("age", ["少年", "大叔"])
def test_theme_overrides_only_explicit_dimensions(age):
    from services.asset_random import _seed_hint

    theme = f"白发红衣{age}，方颌浓眉，手持折扇"
    hint = _seed_hint(theme, [])
    assert f"创作灵感种子：{theme}" in hint
    assert "本次随机性别锁定" not in hint
    line = next(s for s in hint.splitlines() if s.startswith("本次随机角色视觉约束"))
    for label in ("年龄段", "发色", "服饰主色", "脸型与眉眼", "特色器物"):
        assert f"{label}：" not in line
    for label in ("体型", "发型", "服饰廓形"):
        assert f"{label}：" in line


def test_character_prompt_includes_recent_project_visuals(as_role, seeded, monkeypatch):
    from services import asset_random

    pid = seeded["project_id"]
    rows = [
        dict(project_id=pid, kind="character", id=i, updated_at=f"2026-01-{i:02}",
             name=f"姓名{i}", appearance_attrs=json.dumps({
                 "hair_style": f"发式{i}号", "outfit": f"服装{i}号" + "锦" * 60 + "长文末尾",
             }))
        for i in range(1, 11)
    ]
    rows[-2]["appearance_attrs"] = "{"
    rows[-1]["appearance_attrs"] = '{"outfit":"单字段戏服"}'
    rows.append(dict(rows[0], project_id=None, updated_at="2027", name="全局角色",
                     appearance_attrs='{"hair_style":"全局发式"}'))
    captured = []

    def visible(project_id, kind):
        assert (project_id, kind) == (pid, "character")
        return rows

    def generate(instruction, model, deadline):
        captured.append(instruction)
        return '{"name":"新角色","consistency_prompt":"视觉设定"}', "local"

    monkeypatch.setattr(asset_random.assets, "list_visible", visible)
    monkeypatch.setattr(asset_random, "_run_ollama", generate)
    response = as_role("editor").post(f"/api/projects/{pid}/assets/random-character", json={})
    assert response.status_code == 200, response.text
    [hint] = captured
    assert "全局角色" in hint
    assert "全局发式" not in hint and "长文末尾" not in hint
    assert "发式1号" not in hint and "发式2号" not in hint
    assert "单字段戏服" in hint
    for i in range(3, 9):
        assert f"发式{i}号 / 服装{i}号" in hint
    assert "发色、主色调、体型和服饰轮廓" in hint


@pytest.mark.parametrize(("provider", "registered"), [
    ("deepseek", "DeepSeek-api"), ("gemini", "google-gemini"), ("chatgpt", "ChatGPT"),
])
def test_disabled_cloud_text_registration_blocks_explicit_and_slot(
        as_role, seeded, monkeypatch, register_tier, provider, registered):
    from services import asset_random as ar

    code = "disabled-text-test"
    register_tier("text", "cloud", registered, code, enabled=False)
    monkeypatch.setattr(ar.provider_repo, "slot", lambda *a: {"provider": provider, "enabled": 1, "model": code})
    monkeypatch.setattr(ar, "_resolve_secret", lambda *a: "fake-key")
    monkeypatch.setattr(ar.chatgpt_plan, "access_token", lambda *a, **kw: "fake-token")
    monkeypatch.setattr(ar, "_request", lambda *a, **kw: pytest.fail("停用后不应提交"))
    url = f"/api/projects/{seeded['project_id']}/assets/random-character"
    client = as_role("editor")
    for payload in [{"model_code": code, "provider_code": provider}, {}]:
        result = client.post(url, json={"execution_mode": "cloud", **payload})
        assert result.status_code == 422 and "停用" in result.json()["detail"]


@pytest.mark.parametrize(("mode", "expected_calls"), [("cloud", 1), ("local", 2)])
def test_ambiguous_service_failure_retries_only_locally(as_role, seeded, monkeypatch, mode, expected_calls):
    from services import asset_random as ar
    from services.asset_vision_transport import _VisionError

    calls = []

    def fail(*args):
        calls.append(args)
        raise _VisionError(503, "连接中断", unavailable=True)

    provider = "deepseek" if mode == "cloud" else "ollama"
    monkeypatch.setattr(ar, "_run_" + provider, fail)
    monkeypatch.setattr(ar.time, "sleep", lambda _: None)
    result = as_role("editor").post(f"/api/projects/{seeded['project_id']}/assets/random-character", json={
        "execution_mode": mode, "provider_code": provider, "model_code": "unregistered-model",
    })
    assert result.status_code == 503 and len(calls) == expected_calls
