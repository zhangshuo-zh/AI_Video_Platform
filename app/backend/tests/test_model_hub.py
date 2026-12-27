"""模型中心的精确验证定位、默认轨完整性和多窗口并发。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from db import in_transaction
from repositories.providers import providers
from repositories.validation import validations as validation_repo
from test_providers import _payload, _rows


def test_history_scope_before_pagination(as_role):
    client = as_role("admin")
    path = "/api/providers/validations"
    same = {"model": "same-weights", "provider": "hub-scope"}

    def add(cap, backend):
        return validation_repo.record(
            {
                **same,
                "capability": cap,
                "backend": backend,
                "kind": "target_machine",
                "state": "failed",
            }
        )["id"]

    older = add("video", "remote")
    newer = add("video", "remote")
    add("image", "remote")
    for _ in range(51):
        add("video", "local")
    query = {**same, "limit": 1, "capability": "video", "backend": "remote", "only_bad": True}
    for before, wanted in [(None, [newer]), (newer, [older]), (older, [])]:
        response = client.get(path, params={**query, **({"before_id": before} if before else {})})
        assert response.status_code == 200
        assert response.headers["X-Total-Count"] == "2"
        assert [r["id"] for r in response.json()] == wanted
    assert client.get(path, params=same).headers["X-Total-Count"] == "54"
    assert client.get(path, params={**same, "backend": "remote"}).headers["X-Total-Count"] == "3"
    assert client.get(path, params={**same, "capability": "image"}).headers["X-Total-Count"] == "1"
    for invalid in [{"capability": "invalid"}, {"backend": "unknown"}]:
        assert client.get(path, params=invalid).status_code == 422
    assert as_role("viewer").get(path, params=query).status_code == 403


@pytest.mark.parametrize("duplicate", [True, False])
def test_reject_duplicate_or_shadowed_default(as_role, provider_state, duplicate):
    c = as_role("admin")
    rows = _rows(c)
    local = next(r["id"] for r in rows if r["capability"] == "image" and r["backend"] == "local")
    if duplicate:
        body = _payload(rows)
        body.append({**next(r for r in body if r["id"] == local), "is_default": False})
    else:
        body = [r for r in _payload(rows, image_cloud={"is_default": True}) if r["id"] != local]
    assert c.put("/api/providers", json=body).status_code == 422
    assert _payload(_rows(c)) == _payload(rows)


def test_same_revision_only_one_write(as_role, provider_state, monkeypatch):
    items = _rows(as_role("admin"))
    old = {r["id"]: r["version"] for r in items}
    barrier = Barrier(2, timeout=6)
    replace = providers.replace_many

    def simultaneous_write(payload):
        # 放大旧版“已读版本、尚未写入”的窗口。持写锁的实现不等待另一写者。
        if not in_transaction():
            barrier.wait()
        replace(payload)

    monkeypatch.setattr(providers, "replace_many", simultaneous_write)

    def save(label):
        body = _payload(items, image_local={"notes": label})
        response = as_role("admin").put(
            "/api/providers", json=[{**r, "seen_version": old[r["id"]]} for r in body]
        )
        return response.status_code, label

    with ThreadPoolExecutor(2) as pool:
        results = dict(pool.map(save, ("first", "second")))
    assert sorted(results) == [200, 409]
    assert providers.slot("image", "local")["notes"] == results[200]


def test_validation_checks_target_before_writing(fresh_project, clean_queue, as_role):
    from test_validation import _succeeded_job

    job = _succeeded_job(fresh_project("editor"))
    client = as_role("admin")
    path = f"/api/providers/validate-job/{job['id']}"
    params = {
        "capability": "video",
        "backend": "local",
        "provider": job["provider_code"],
        "model": job["model_code"],
        "kind": "artifact_review",
        "passed": False,
        "match_target": True,
    }
    before = validation_repo.count()
    for field, value in [
        ("capability", "image"),
        ("backend", "remote"),
        ("provider", ""),
        ("provider", "other"),
        ("model", "other"),
        ("job_id", job["id"] + 1),
    ]:
        res = client.post(path, json={**params, field: value})
        assert res.status_code == 422 and "不匹配" in res.json()["detail"]
        assert validation_repo.count() == before
    response = client.post(path, json=params)
    assert response.status_code == 200 and response.json()["state"] == "failed"
    assert validation_repo.count() == before + 1
