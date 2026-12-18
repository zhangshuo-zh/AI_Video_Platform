import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import jobfiles
from asset_studio_pkg import batches
from config import FILES_DIR
from db import get_conn
from repositories.content import assets, episodes, shots
from repositories.jobs import jobs
from test_asset_studio import PNG, _make_job


def _step(purpose, **changes):
    return {"purpose": purpose, "image_prompt": "孤立的铜盘", "execution_mode": "local",
            "provider_code": "mock", "model_code": "mock-1", **changes}


def _scene(client, fresh_project):
    project = fresh_project("editor")
    body = {"kind": "prop", "name": "纳灵仪", "consistency_prompt": "黑铜盘"}
    result = client.post(f"/api/projects/{project}/assets", json=body)
    assert result.status_code == 201
    asset = result.json()
    return project, asset, body


def _finish(job_id):
    output = jobfiles.job_dir(job_id) / "outputs" / "plate.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(PNG)
    worker = "asset-batch-test"
    assert jobs.claim_next(worker, 60)["id"] == job_id
    jobs.set_running(job_id, worker)
    jobs.succeed(job_id, worker, "", [jobfiles.relative(output)], 0)


def test_slot_replacement_preserves_shot_and_job_image_references(as_role, fresh_project, delete_guard, clean_queue):
    client = as_role("editor")
    project, asset, _ = _scene(client, fresh_project)
    asset_id = asset["id"]
    old_path = f"{asset_id}/old-front.png"
    file = FILES_DIR / old_path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(PNG)
    assets.replace_image_slot(asset_id, old_path, "正面全貌")
    ep = episodes.create(project, "第一集")
    shot = shots.create(ep["id"], "", "", 3.0, [asset_id], first_frame_image=f"/files/{old_path}")
    job = _make_job(project, "image", ["op:asset_image", f"asset:{asset_id}"], files={"new.png": PNG})
    with get_conn() as conn:
        conn.execute("UPDATE job SET params_json = ? WHERE id = ?",
                     (json.dumps({"image": str(FILES_DIR / old_path)}), job["id"]))
    result = client.post(f"/api/assets/{asset_id}/generated-images",
                         json={"job_id": job["id"], "replace_purpose": "正面全貌"})
    assert result.status_code == 200, result.text
    assert old_path not in result.json()["ref_images"]
    assert client.get(f"/files/{old_path}").content == PNG
    assert shots.get(shot["id"])["first_frame_image"] == f"/files/{old_path}"
    with get_conn() as conn:
        conn.execute("UPDATE shot SET first_frame_image = '' WHERE id = ?", (shot["id"],))
    assert assets.image_reference_state(old_path) is True


def test_english_source_survives_chinese_edits_by_older_clients(as_role, fresh_project):
    client = as_role("editor")
    _, asset, body = _scene(client, fresh_project)
    url = f"/api/assets/{asset['id']}"
    translated = client.put(url, json={**body, "consistency_prompt_en": "black bronze disc",
                                       "consistency_prompt_en_source": "黑铜盘"}).json()
    assert translated["consistency_prompt_en_source"] == "黑铜盘"
    edited = client.put(url, json={**body, "consistency_prompt": "白玉盘"}).json()
    assert edited["consistency_prompt_en_source"] == "黑铜盘"
    assert edited["consistency_prompt_en"] == "black bronze disc"
    independent = client.put(url, json={**body, "consistency_prompt": "白玉盘",
                                        "consistency_prompt_en": "white jade disc",
                                        "consistency_prompt_en_source": ""}).json()
    assert independent["consistency_prompt_en_source"] == ""
    assert client.get(url).json()["version"] == independent["version"]


def test_batch_resumes_after_page_exit_and_retries_only_failed_import(as_role, fresh_project, clean_queue, monkeypatch):
    client = as_role("editor")
    project, asset, _ = _scene(client, fresh_project)
    url = f"/api/projects/{project}/assets/{asset['id']}/generation-steps"
    body = {"request_key": "plate-batch", "steps": [_step("正面全貌"), _step("比例对照", depends_on_first=True)]}
    accepted = client.post(url, json=body)
    assert accepted.status_code == 202, accepted.text
    assert client.post(url, json=body).json() == accepted.json()
    assert client.post(url, json={**body, "steps": [_step("材质细节")]}).status_code == 409
    assert as_role("outsider").get(url).status_code == 404

    image_refs = []
    submit = batches.submit_generation

    def submit_mock(project_id, payload, actor):
        # 假适配器没有参考图参数。记录实际请求再交给原准入路径。
        if payload.params.get("image"):
            image_refs.append(payload.params["image"])
            payload = payload.model_copy(update={"params": {}})
        return submit(project_id, payload, actor)

    monkeypatch.setattr(batches, "submit_generation", submit_mock)
    batches.tick()
    root_id = client.get(url).json()[0]["job_id"]
    _finish(root_id)
    batches.tick()
    lead_path = json.loads(assets.get(asset["id"])["ref_images"])[0]
    batches.tick()
    step = client.get(url).json()[1]
    assert image_refs == [lead_path]
    _finish(step["job_id"])

    with monkeypatch.context() as patch:
        def broken_import(*args, **kwargs):
            raise OSError("模拟单步入槽失败")
        patch.setattr(batches, "import_generated_image_tx", broken_import)
        batches.tick()
    state = client.get(url).json()
    assert [row["status"] for row in state] == ["imported", "failed"]
    assert client.post(f"{url}/{step['id']}/retry").status_code == 204
    batches.tick()
    state = client.get(url).json()
    assert [row["status"] for row in state] == ["imported"] * 2
    assert [row["job_id"] for row in state] == [root_id, step["job_id"]]
    assert json.loads(assets.get(asset["id"])["ref_images"])[0] == lead_path


def test_two_workers_cannot_process_the_same_step(as_role, fresh_project, clean_queue, monkeypatch):
    client = as_role("editor")
    project, asset, _ = _scene(client, fresh_project)
    url = f"/api/projects/{project}/assets/{asset['id']}/generation-steps"
    assert client.post(url, json={"request_key": "once", "steps": [_step("正面全貌")]}).status_code == 202
    enter, release = Event(), Event()
    attempted = []
    advance = batches._advance

    def paused(step):
        attempted.append(step["id"])
        enter.set()
        assert release.wait(6)
        advance(step)

    monkeypatch.setattr(batches, "_advance", paused)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(batches.tick)
        try:
            assert enter.wait(3)
            pool.submit(batches.tick).result(timeout=3)
            assert len(attempted) == 1
        finally:
            release.set()
        first.result(timeout=6)
    assert client.get(url).json()[0]["status"] == "queued"


def test_late_first_image_cannot_replace_a_newer_batch(as_role, fresh_project, clean_queue):
    client = as_role("editor")
    project, asset, _ = _scene(client, fresh_project)
    url = f"/api/projects/{project}/assets/{asset['id']}/generation-steps"
    first = [_step("正面全貌"), _step("比例对照", depends_on_first=True)]
    assert client.post(url, json={"request_key": "older", "steps": first}).status_code == 202
    batches.tick()
    older_job = client.get(url).json()[0]["job_id"]
    assert jobs.claim_next("older", 60)["id"] == older_job
    jobs.set_running(older_job, "older")

    assert client.post(url, json={"request_key": "newer", "steps": first[:1]}).status_code == 202
    batches.tick()
    newer_job = client.get(url).json()[0]["job_id"]
    assert jobs.claim_next("newer", 60, limits={"global": 2, "per": {"image": 2}})["id"] == newer_job
    jobs.set_running(newer_job, "newer")
    for job_id, worker in ((newer_job, "newer"), (older_job, "older")):
        output = jobfiles.job_dir(job_id) / "outputs" / "plate.png"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(PNG)
        jobs.succeed(job_id, worker, "", [jobfiles.relative(output)], 0)
        batches.tick()
        if worker == "newer":
            expected_images = assets.get(asset["id"])["ref_images"]
    assert assets.get(asset["id"])["ref_images"] == expected_images
    steps = client.get(url).json()
    assert [step["status"] for step in steps] == ["imported", "superseded", "superseded"]
    assert steps[2]["job_id"] is None


def test_new_batch_supersedes_only_unsubmitted_old_work(as_role, fresh_project, clean_queue, monkeypatch):
    client = as_role("editor")
    project, asset, body = _scene(client, fresh_project)
    url = f"/api/projects/{project}/assets/{asset['id']}/generation-steps"
    other = client.post(f"/api/projects/{project}/assets", json={**body, "name": "铜镜"}).json()
    other_url = f"/api/projects/{project}/assets/{other['id']}/generation-steps"
    variant = client.post(f"/api/assets/{asset['id']}/variants",
                          json={"variant_type": "prop_form", "name": "展开"}).json()

    def enqueue(key, steps, endpoint=url, variant_id=None):
        result = client.post(endpoint, json={"request_key": key, "variant_id": variant_id, "steps": steps})
        assert result.status_code == 202, result.text
        return result.json()

    submitted = enqueue("submitted", [_step("材质细节")])[0]
    batches.tick()
    queued = client.get(url).json()[0]
    assert queued["job_id"] and queued["status"] == "queued"

    old_steps = [_step("正面全貌"), _step("比例对照", depends_on_first=True), _step("背面")]
    lead, dependent, unrelated = enqueue("older", old_steps)
    other_variant = enqueue("variant", old_steps[:1], variant_id=variant["id"])[0]
    enqueue("other-asset", old_steps[:1], other_url)
    advance = batches._advance
    new_steps = [_step("正面全貌"), _step("材质细节")]

    def replace_before_dispatch(step):
        if step["id"] == lead["id"]:
            enqueue("newer", new_steps)
        advance(step)

    monkeypatch.setattr(batches, "_advance", replace_before_dispatch)
    batches.tick()
    current = {row["id"]: row for row in client.get(url).json()}
    for row in (lead, dependent):
        assert current[row["id"]]["status"] == "superseded"
        assert current[row["id"]]["job_id"] is None
    assert current[submitted["id"]] == queued
    assert current[unrelated["id"]]["status"] == "queued"
    assert current[other_variant["id"]]["status"] == "queued"
    assert client.get(other_url).json()[0]["status"] == "queued"
    assert enqueue("older", old_steps) == [current[row["id"]] for row in (lead, dependent, unrelated)]
    assert all(row["status"] == "waiting" for row in enqueue("newer", new_steps))
