"""镜序写回按原始顺序比较，镜头设定版本不参与。"""
from test_shots import _episode, _shot


def test_镜序提交拒绝过期顺序且旧请求仍兼容(as_role, fresh_project):
    _, eid = _episode(fresh_project)
    client = as_role("editor")
    a, b, c = [_shot(client, eid, summary=summary)["id"] for summary in ("起", "承", "转")]
    path = f"/api/episodes/{eid}/shots"
    first = [c, a, b]
    assert client.put(f"{path}/reorder", json={"shot_ids": first, "expected_shot_ids": [a, b, c]}).status_code == 200
    conflict = client.put(f"{path}/reorder", json={"shot_ids": [b, a, c], "expected_shot_ids": [a, b, c]})
    assert conflict.status_code == 409 and "镜头顺序" in conflict.json()["detail"]
    assert [s["id"] for s in client.get(path).json()] == first
    assert client.put(f"{path}/reorder", json={"shot_ids": [a, b, c]}).status_code == 200


def test_镜头增减后客户端按过期快照提交返回冲突(as_role, fresh_project):
    _, eid = _episode(fresh_project)
    client = as_role("editor")
    a, b, c = [_shot(client, eid, summary=summary)["id"] for summary in ("起", "承", "转")]
    path = f"/api/episodes/{eid}/shots"
    conflict = client.put(f"{path}/reorder", json={"shot_ids": [b, a], "expected_shot_ids": [a, b]})
    assert conflict.status_code == 409
    assert [s["id"] for s in client.get(path).json()] == [a, b, c]
    assert client.put(f"{path}/reorder", json={"shot_ids": [b, a]}).status_code == 422


def test_镜序请求契约声明原顺序为可选(app):
    spec = app.openapi()
    operation = spec["paths"]["/api/episodes/{episode_id}/shots/reorder"]["put"]
    ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    schema = spec["components"]["schemas"][ref.rsplit("/", 1)[1]]
    assert "expected_shot_ids" in schema["properties"]
    assert schema["required"] == ["shot_ids"]
