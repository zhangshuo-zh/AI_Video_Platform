"""单镜头生产工作台与资产影响分析（任务书 §6.1、§6.3、场景二与场景三）。

要钉住的三件事：

1. **正式产物只有一个定义**：最新一条"成功且签过通过"的作业。
   工作台不许自己另挑一条"看起来更新"的产物显示给用户——那会出现
   "工作台说 v3 是正式的、成片拼的是 v2"。
2. **没接线的音频不能给动作**：音频段只报状态与原因，不出现"提交"这条路。
3. **影响分析必须把形态引用算进来**：改一套衣服也是改动；
   只查直接引用会漏掉最常见的那一类。
"""
import json

import production
import services
from repositories.content import assets as asset_repo, shots

# ---------------------------------------------------------------- 建数据


def _setup(client, n_shots=1):
    pid = client.post("/api/projects", json={"name": "镜头工作台", "description": "",
                                             "tags": []}).json()["id"]
    eid = client.post(f"/api/projects/{pid}/episodes",
                      json={"title": "第 1 集"}).json()["id"]
    sids = [client.post(f"/api/episodes/{eid}/shots", json={
        "summary": f"第 {i + 1} 镜", "prompt": "提示词", "duration": 5,
        "asset_ids": []}).json()["id"] for i in range(n_shots)]
    return pid, eid, sids


def _video_job(pid, eid, sid, client, source_version: str = "", resources=None):
    """一条成功但没签字的本地视频作业，产物在盘上。

    `source_version` 由调用方在**建作业之前**算好传进来——它就是"这条产物
    是按哪一版源内容生的"那份快照，真提交路径上由 `submit_job` 填。
    """
    from repositories.jobs import jobs as job_repo
    import jobfiles
    row = job_repo.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": "fastmetal", "model_code": "fastmetal-1.3b-qad",
        "adapter_version": "test", "prompt_snapshot": "工作台", "params": {},
        "input_refs": [], "source_version": source_version})
    claimed = job_repo.claim_next("wb-worker", 60)
    assert claimed is not None and claimed["id"] == row["id"]
    _logs, outputs = jobfiles.ensure_dirs(row["id"])
    target = outputs / "out.mp4"
    target.write_bytes(b"fake-video-bytes")
    job_repo.succeed(row["id"], "wb-worker", "", [jobfiles.relative(target)], 1, resources=resources)
    return job_repo.get(row["id"])


def _sign(pid, job_id, client, decision="approved"):
    from repositories.reviews import reviews
    from repositories.jobs import jobs
    version = services.artifact_version(jobs.get(job_id))
    me = client.get("/api/auth/me").json()["user"]["id"]
    return reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job_id,
                               gate_id=None, base_version=version, anchor="artifact",
                               decision=decision, note="测试", user_id=me)


# ---------------------------------------------------------------- 八段


def test_工作台八段齐全且键名是界面契约(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "第 1 集"}).json()["id"]
    sid = c.post(f"/api/episodes/{eid}/shots", json={
        "summary": "一镜", "prompt": "提示词", "duration": 5, "asset_ids": [],
        "shot_size": "特写"}).json()["id"]
    out = c.get(f"/api/shots/{sid}/workbench").json()
    for key in ("setting", "refs", "keyframes", "videos", "audio",
                "preview", "review", "compose_ready", "precheck"):
        assert key in out, f"工作台缺段：{key}"
    assert out["setting"]["shot_size"] == "特写"
    assert out["setting"]["revision"] >= 1
    assert out["videos"]["formal_job_id"] is None
    assert out["keyframes"]["jobs"] == []


def test_正式视频只认签过通过的那条(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    out = production.shot_workbench(sid)
    assert out["videos"]["jobs"][0]["status"] == "succeeded"
    # 没签字就没有"正式视频"：这条口径与 composition/timeline.build 同源
    assert out["videos"]["formal_job_id"] is None
    assert out["compose_ready"]["video_ok"] is False

    _sign(pid, int(job["id"]), c)
    out = production.shot_workbench(sid)
    assert out["videos"]["formal_job_id"] == int(job["id"])
    assert out["compose_ready"]["video_ok"] is True
    assert out["compose_ready"]["signed_ok"] is True
    assert out["review"]["pending"] == []


def test_引用形态的工作台不能因为父资产是Row就炸(as_role, fresh_project, clean_queue):
    """六场景真跑时炸出来的那条：`get_many` 回的是 sqlite3.Row，没有 `.get()`。

    过去的用例都只建"引用资产、不引用形态"的镜头，所以这一段从来没被执行到；
    而"分镜必须引用到具体形态"正是任务书 §5.3 的硬要求，是真实主路径。
    这条用例钉的是：**任何引用了形态的镜头都要能打开工作台，并且形态行带上父资产名**。
    """
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = c.post(f"/api/projects/{pid}/episodes", json={"title": "第 1 集"}).json()["id"]
    aid = c.post(f"/api/projects/{pid}/assets", json={
        "kind": "character", "name": "掌灯人", "summary": "", "consistency_prompt": "",
        "aliases": [], "tags": [], "scope": "project"}).json()["id"]
    vid = c.post(f"/api/assets/{aid}/variants", json={
        "variant_type": "outfit", "name": "旧袍", "prompt": "灰布旧袍"}).json()["id"]
    sid = c.post(f"/api/episodes/{eid}/shots", json={
        "summary": "举灯", "prompt": "夜", "duration": 5,
        "asset_ids": [aid], "variant_ids": [vid]}).json()["id"]

    resp = c.get(f"/api/shots/{sid}/workbench")
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert [a["name"] for a in out["refs"]["assets"]] == ["掌灯人"]
    variant = out["refs"]["variants"][0]
    assert variant["name"] == "旧袍" and variant["parent_name"] == "掌灯人"
    assert out["refs"]["missing_assets"] == [] and out["refs"]["missing_variants"] == []

    # 同一条链再走一次"有成功但未签字的视频作业"的状态：
    # `review.pending` 过去直接把 sqlite3.Row 放进响应，FastAPI 序列化时才炸
    # （PydanticSerializationError: Unable to serialize unknown type: sqlite3.Row）。
    # 只有走 HTTP 才量得到这一格，所以这里坚持用 client 而不是直接调函数。
    _video_job(pid, eid, sid, c)
    again = c.get(f"/api/shots/{sid}/workbench")
    assert again.status_code == 200, again.text
    pending = again.json()["review"]["pending"]
    assert len(pending) == 1 and set(pending[0]) >= {"job_id", "prompt", "finished_at"}


def test_驳回的签字不算正式产物(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    _sign(pid, int(job["id"]), c, decision="rejected")
    out = production.shot_workbench(sid)
    assert out["videos"]["formal_job_id"] is None
    assert out["review"]["pending"], "被驳回的镜头要回到待办，而不是消失"


def test_音频段说清没接线(as_role, fresh_project, clean_queue):
    """今天 `runners.build()` 里没有 tts／music 分支，工作台必须照实说。"""
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    out = production.shot_workbench(sid)
    assert out["audio"]["engines"]["tts"]["runner_wired"] is False
    assert out["audio"]["engines"]["music"]["runner_wired"] is False
    assert "尚未接入" in out["compose_ready"]["engine_note"]


def test_生成无阻塞且视频已通过可直接合成(as_role, fresh_project, clean_queue, monkeypatch):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    _sign(pid, int(job["id"]), c)
    import precheck
    monkeypatch.setattr(precheck, "shot_precheck",
                        lambda *a, **k: {"status": precheck.PASS, "items": [],
                                         "total": 0, "blocking": 0,
                                         "warnings": 0, "passed": 0})
    out = production.shot_workbench(sid)
    assert out["compose_ready"]["can_generate"] is True
    assert out["compose_ready"]["can_compose"] is True
    assert out["compose_ready"]["blockers"] == []


# ---------------------------------------------------------------- 影响分析


def test_改资产会点名引用它的镜头(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    aid = c.post(f"/api/projects/{pid}/assets", json={
        "kind": "character", "name": "阿昭", "summary": "", "aliases": [],
        "tags": [], "scope": "project"}).json()["id"]
    c.put(f"/api/shots/{sid}", json={"summary": "一镜", "prompt": "提示词",
                                     "duration": 5, "asset_ids": [aid]})
    out = c.get(f"/api/assets/{aid}/impact").json()
    assert out["counts"]["referencing"] == 1
    assert out["shots"][0]["shot_id"] == sid
    assert out["shots"][0]["recommend"] == "还没生成过"


def test_改了资产之后已生成的视频被标过期(as_role, fresh_project, clean_queue):
    """场景三的正题：动一下资产，要能看见"哪一镜的哪条产物不再作数"。"""
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    aid = c.post(f"/api/projects/{pid}/assets", json={
        "kind": "character", "name": "阿昭", "summary": "", "aliases": [],
        "tags": [], "scope": "project"}).json()["id"]
    c.put(f"/api/shots/{sid}", json={"summary": "一镜", "prompt": "提示词",
                                     "duration": 5, "asset_ids": [aid]})
    # 快照在改资产之前算：真提交路径上就是 submit_job 里那一刻的指纹
    snap = services.shot_source_version(shots.get(sid),
                                       loaded_assets={aid: asset_repo.get(aid)})
    job = _video_job(pid, eid, sid, c, source_version=snap)
    _sign(pid, int(job["id"]), c)
    c.put(f"/api/assets/{aid}", json={"kind": "character", "name": "阿昭",
                                      "summary": "换了描述",
                                      "consistency_prompt": "新的提示词",
                                      "aliases": [], "tags": [], "scope": "project",
                                      "seen_version": ""})
    out = c.get(f"/api/assets/{aid}/impact").json()
    assert out["counts"]["stale"] == 1
    assert "源已变" in out["shots"][0]["recommend"]


def test_形态引用也算影响范围(as_role, fresh_project, clean_queue):
    """只查直接引用会漏掉"改了一套衣服"——那正是最常见的改动。"""
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    aid = c.post(f"/api/projects/{pid}/assets", json={
        "kind": "character", "name": "阿昭", "summary": "", "aliases": [],
        "tags": [], "scope": "project"}).json()["id"]
    vid = c.post(f"/api/assets/{aid}/variants", json={
        "variant_type": "outfit", "name": "常服", "prompt": ""}).json()["id"]
    c.put(f"/api/shots/{sid}", json={"summary": "一镜", "prompt": "提示词",
                                     "duration": 5, "asset_ids": [aid],
                                     "variant_ids": [vid]})
    out = c.get(f"/api/assets/{aid}/impact").json()
    assert out["counts"]["referencing"] == 1
    rows = production.referencing_shots(aid)
    assert rows and int(rows[0]["shot_id"]) == sid
    # 形态引用这条分支单独验一次：`_checked_variant_ids` 会把父资产一起写进
    # asset_ids，所以界面上造不出"只指形态不指人"的行——那就直接查仓储那条
    # EXISTS 分支能不能把这一镜捞回来（它捞的是 variant_ids，不是 asset_ids）。
    from repositories.production import production as prod_repo
    only_variant = shots.update(sid, "一镜", "提示词", 5, [], [vid])
    assert json.loads(only_variant["asset_ids"]) == []
    assert [int(r["shot_id"]) for r in prod_repo.referencing_shot_rows(aid)] == [sid]


def test_工作台与影响分析都不越权(as_role, people, fresh_project, clean_queue):
    owner = as_role("editor")
    pid, eid, (sid,) = _setup(owner)
    aid = owner.post(f"/api/projects/{pid}/assets", json={
        "kind": "scene", "name": "崖顶", "summary": "", "aliases": [], "tags": [],
        "scope": "project"}).json()["id"]
    outsider = as_role("outsider")
    assert outsider.get(f"/api/shots/{sid}/workbench").status_code == 404
    assert outsider.get(f"/api/assets/{aid}/impact").status_code == 404


def test_镜头列表和正式预览复用同一次产物扫描(as_role, clean_queue, monkeypatch):
    import jobfiles
    import precheck
    from collections import Counter
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    _sign(pid, job["id"], c)
    monkeypatch.setattr(precheck, "shot_precheck", lambda *_: {"status": precheck.PASS, "items": [],
                        "total": 0, "blocking": 0, "warnings": 0, "passed": 0})
    observed = Counter()
    original = jobfiles.artifacts_many
    def scan(manifests):
        observed.update(manifests)
        return original(manifests)
    monkeypatch.setattr(jobfiles, "artifacts_many", scan)
    out = c.get(f"/api/shots/{sid}/workbench")
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["preview"]["formal_video"] == body["videos"]["jobs"][0]
    assert observed[job["result_paths_json"]] == 1, observed


def test_reference_usage_comes_from_execution_and_replacement_is_selective(as_role, clean_queue):
    from config import FILES_DIR
    from repositories.jobs import jobs as job_repo

    client = as_role("editor")
    pid, eid, (selected, untouched, other) = _setup(client, n_shots=3)
    asset = asset_repo.create(pid, "character", "侧身", "", "", [])
    aid = asset["id"]
    old, new = f"{aid}/old.png", f"{aid}/new.png"
    (FILES_DIR / str(aid)).mkdir(parents=True, exist_ok=True)
    for path in (old, new):
        (FILES_DIR / path).write_bytes(b"test")
        asset_repo.add_image(aid, path)

    receipt = {"runner": "mlx-video", "image": str(FILES_DIR.resolve() / old)}
    used = _video_job(pid, eid, selected, client, resources=receipt)
    _sign(pid, used["id"], client)
    _video_job(pid, eid, untouched, client, resources=receipt)
    _video_job(pid, eid, other, client, resources={"runner": "fastmetal", "image": old})
    shots.set_frame_image(selected, first_frame_image=f"/files/{old}")
    shots.set_frame_image(untouched, first_frame_image=new)
    url = f"/api/projects/{pid}/assets/{aid}/reference-usage"
    result = client.get(url)
    assert result.status_code == 200, result.text
    by_shot = {row["shot_id"]: row for row in result.json()}
    assert set(by_shot) == {selected, untouched}
    assert by_shot[selected]["signed"] and by_shot[selected]["replaceable"]
    assert not by_shot[untouched]["replaceable"]

    item = {"shot_id": selected, "field": "first_frame_image", "expected": f"/files/{old}"}
    mixed = [item, {**item, "shot_id": untouched}]
    assert client.post(url, json={"old_path": old, "new_path": new, "changes": mixed}).status_code == 409
    assert shots.get(selected)["first_frame_image"] == f"/files/{old}"
    response = client.post(url, json={"old_path": old, "new_path": new, "changes": [item]})
    assert response.status_code == 200 and response.json() == {"updated": 1}, response.text
    assert shots.get(selected)["first_frame_image"] == new
    assert shots.get(untouched)["first_frame_image"] == new
    assert shots.get(other)["first_frame_image"] == ""
    assert job_repo.get(used["id"])["resources_json"] == used["resources_json"]
    assert client.post(url, json={"old_path": old, "new_path": new, "changes": [item]}).status_code == 409
    assert as_role("outsider").get(url).status_code == 404

    # 旧图摘出图库后，回执仍能打开同一个文件，并仅允许恢复到用过它的帧位置。
    assert client.delete(f"/api/assets/{aid}/images", params={"path": old}).status_code == 200
    assert client.get(f"/files/{old}").content == b"test"
    new_receipt = {"runner": "mlx-video", "image": new}
    _video_job(pid, eid, selected, client, resources=new_receipt)
    _video_job(pid, eid, other, client, resources=new_receipt)
    history = client.get(url).json()
    assert any(row["path"] == old and row["image_available"] for row in history)
    rollback = {"old_path": new, "new_path": old, "changes": [{**item, "expected": new}]}
    wrong_shot = {**item, "shot_id": other, "expected": ""}
    assert client.post(url, json={**rollback, "changes": [wrong_shot]}).status_code == 422
    assert client.post(url, json=rollback).json() == {"updated": 1}
    assert shots.get(selected)["first_frame_image"] == old
    assert shots.get(other)["first_frame_image"] == ""


def test_character_appearances_select_signed_job_per_referencing_shot(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (linked, unrelated) = _setup(c, n_shots=2)
    aid = asset_repo.create(pid, "character", "出镜", "", "", [])["id"]
    variant = c.post(f"/api/assets/{aid}/variants",
                     json={"variant_type": "outfit", "name": "常服"}).json()
    response = c.put(f"/api/shots/{linked}", json={
        "summary": "转身", "asset_ids": [aid], "variant_ids": [variant["id"]],
    })
    assert response.status_code == 200, response.text
    approved = _video_job(pid, eid, linked, c)
    _sign(pid, approved["id"], c)
    newest = _video_job(pid, eid, linked, c)
    outside = _video_job(pid, eid, unrelated, c)
    _sign(pid, outside["id"], c)
    url = f"/api/projects/{pid}/assets/{aid}/appearances"
    rows = c.get(url).json()
    assert [(row["shot_id"], row["job_id"], row["variant_names"], row["artifact_index"]) for row in rows] == [
        (linked, approved["id"], ["常服"], 0),
    ]
    _sign(pid, newest["id"], c)
    assert c.get(url).json()[0]["job_id"] == newest["id"]
    assert as_role("outsider").get(url).status_code == 404


def test_workbench_rework_submission_keeps_source_on_same_shot(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid, other) = _setup(c, n_shots=2)
    source = _video_job(pid, eid, sid, c)
    base = {"project_id": pid, "episode_id": eid, "shot_id": sid, "capability": "video",
            "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1",
            "prompt": "改过的提示词", "params": {"seconds": 1.0}, "rework_of_job_id": source["id"]}
    assert c.post("/api/jobs", json={**base, "shot_id": other}).status_code == 422
    assert c.post("/api/jobs", json={**base, "capability": "image"}).status_code == 422
    assert not c.get(f"/api/shots/{other}/workbench?job_id={source['id']}").json()["videos"]["jobs"]
    result = c.post("/api/jobs", json=base)
    assert result.status_code == 202, result.text
    new_id = result.json()["id"]
    detail = c.get(f"/api/jobs/{new_id}").json()
    assert detail["rework_of_job_id"] == source["id"]
    assert detail["retry_of_job_id"] is None
    assert detail["prompt_snapshot"] == base["prompt"]
    versions = c.get(f"/api/shots/{sid}/workbench?job_id={new_id}").json()["videos"]["jobs"]
    assert {item["job_id"]: item["rework_of_job_id"] for item in versions}[new_id] == source["id"]


def test_workbench_loads_older_rework_sources_together(as_role, monkeypatch):
    from db import transaction
    from repositories.jobs import jobs

    c = as_role("editor")
    pid, eid, (sid, other) = _setup(c, n_shots=2)

    def make_job(shot_id, source=None):
        return jobs.create({"project_id": pid, "episode_id": eid, "shot_id": shot_id,
                            "capability": "video", "kind": "video_local", "execution_mode": "local",
                            "provider_code": "mock", "model_code": "mock-1",
                            "rework_of_job_id": source})["id"]

    with transaction() as conn:
        first, second, foreign = make_job(sid), make_job(sid), make_job(other)
        for source in [first, second, first, foreign] + [None] * 46:
            make_job(sid, source)
        conn.execute("UPDATE job SET status='cancelled' WHERE project_id=?", (pid,))

    batches = []
    original = jobs.get_many

    def record_batch(ids, **kwargs):
        batches.append(set(ids))
        return original(ids, **kwargs)

    monkeypatch.setattr(jobs, "get_many", record_batch)
    resp = c.get(f"/api/shots/{sid}/workbench")
    assert resp.status_code == 200, resp.text
    versions = [row["job_id"] for row in resp.json()["videos"]["jobs"]]
    assert len(versions) == 52 and versions[-2:] == [second, first]
    assert foreign not in versions
    assert batches.count({first, second, foreign}) == 1


def test_workbench_and_checklist_fetch_only_current_shot_audio(as_role, monkeypatch, clean_queue):
    from repositories.audio import clips

    c = as_role("editor")
    pid, eid, (sid, other) = _setup(c, n_shots=2)
    job = _video_job(pid, eid, sid, c)
    for shot_id in [sid, other, None]:
        clips.create(project_id=pid, episode_id=eid, shot_id=shot_id, kind="dialogue",
                     speaker="角色", text="对白", created_by=None)

    reads = []
    original = clips.list

    def record_rows(*args, **kwargs):
        rows = original(*args, **kwargs)
        reads.append([row["shot_id"] for row in rows])
        return rows

    monkeypatch.setattr(clips, "list", record_rows)
    workbench = c.get(f"/api/shots/{sid}/workbench")
    assert workbench.status_code == 200, workbench.text
    assert len(workbench.json()["audio"]["clips"]) == 1
    checklist = c.get(f"/api/jobs/{job['id']}/review-checklist")
    assert checklist.status_code == 200, checklist.text
    audio = next(item for item in checklist.json()["auto"] if item["code"] == "audio.ready")
    assert audio["level"] == "warn" and audio["detail"].startswith("1 条")
    assert reads == [[sid], [sid]]


def test_episode_shot_tasks_follow_latest_video_and_current_decision(as_role, clean_queue):
    from repositories.jobs import jobs as job_repo

    c = as_role("editor")
    pid, eid, (first, second) = _setup(c, n_shots=2)
    source = _video_job(pid, eid, second, c)
    asset = c.post(f"/api/projects/{pid}/assets",
                   json={"name": "待补参考图", "kind": "character"}).json()
    assert c.put(f"/api/shots/{first}", json={"summary": "一镜", "duration": 5,
                                             "asset_ids": [asset["id"]]}).status_code == 200

    path = f"/api/projects/{pid}/production?episode_id={eid}&include_shot_tasks=true"

    def tasks():
        response = c.get(path)
        assert response.status_code == 200, response.text
        return response.json()["board"]["shot_tasks"]

    def sign(jid, decision):
        response = c.post(f"/api/jobs/{jid}/review-sign",
                          json={"anchor": "artifact", "decision": decision, "note": "核对当前版本"})
        assert response.status_code == 200, response.text

    assert [(item["group"], item["shot_id"]) for item in tasks()] == [("assets", first), ("review", second)]
    sign(source["id"], "returned")
    assert tasks()[1]["group"] == "rework"
    queued = c.post("/api/jobs", json={
        "project_id": pid, "episode_id": eid, "shot_id": second, "capability": "video",
        "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1",
        "prompt": "返工", "rework_of_job_id": source["id"]})
    assert queued.status_code == 202, queued.text
    replacement_id = queued.json()["id"]
    assert tasks()[1]["note"] == "返工作业进行中"

    import jobfiles

    claimed = job_repo.claim_next("wb-next", 60)
    assert claimed["id"] == replacement_id
    _, outputs = jobfiles.ensure_dirs(replacement_id)
    video = outputs / "new.mp4"
    video.write_bytes(b"second version")
    job_repo.succeed(replacement_id, "wb-next", "", [jobfiles.relative(video)], 1)
    replacement = tasks()[1]
    assert (replacement["group"], replacement["job_id"], replacement["source_job_id"],
            replacement["replacement_ready"]) == ("rework", replacement_id, source["id"], True)
    sign(replacement_id, "approved")
    assert [item["group"] for item in tasks()] == ["assets"]


def test_逐镜审核只读取本镜工作版且无效采用不得回退(as_role, clean_queue, monkeypatch):
    from db import get_conn
    from repositories.jobs import jobs

    client = as_role("editor")
    pid, eid, (first, second) = _setup(client, n_shots=2)
    old = _video_job(pid, eid, first, client)["id"]
    latest = _video_job(pid, eid, first, client)["id"]
    other = _video_job(pid, eid, second, client)["id"]
    read = jobs.working_videos
    assert {sid: row["id"] for sid, row in read(eid).items()} == {first: latest, second: other}
    observed = []

    def track(*args, **kwargs):
        selected = read(*args, **kwargs)
        observed.append(set(selected))
        return selected

    monkeypatch.setattr(jobs, "working_videos", track)
    info = production.shot_workbench(first, job_id=old)
    assert info["compose_ready"]["job_id"] == latest
    assert observed and all(ids == {first} for ids in observed), observed
    assert {s["id"] for s in info["shot_index"]} == {first, second}

    for job_id in (old, other):
        with get_conn() as conn:
            conn.execute("UPDATE shot SET adopted_video_json = ? WHERE id = ?",
                         (json.dumps({"job_id": job_id}), first))
        selected = read([eid], shot_id=first)
        assert {sid: r["id"] for sid, r in selected.items()} == ({first: old} if job_id == old else {})
        assert read(eid, shot_id=second, review_only=True)[second]["id"] == other
