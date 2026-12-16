"""阶段 E-1：资源类并发与多 worker 心跳。

三条必须成立的事：
  * 默认仍是"全局 1／每类 1"——升级不会让 16GB 机器同时跑两条视频；
  * 抬了上限以后，**不同**资源类可以并行，同一类仍按格数封顶；
  * 两个 worker 同时领，只能有一条拿到（原子领取不会重复执行）。

心跳用临时 worker id，结束前把这两个进程标成很久以前，不留给后面的用例。
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import db
import worker
from db import get_conn
from repositories.jobs import jobs as job_repo, resource_class


def _job(project_id: int, user_id: int, *, capability="text",
         provider="mock", priority=0) -> dict:
    # kind 是库里的稳定枚举，不是随便写的标签：文本/图片直接用 capability，
    # 视频与合成都落 video_local（合成也是本地视频作业）。
    kind = {"text": "text", "image": "image"}.get(capability, "video_local")
    return job_repo.create({
        "project_id": project_id, "episode_id": None, "shot_id": None,
        "capability": capability, "kind": kind, "execution_mode": "local",
        "provider_code": provider, "model_code": "mock-1",
        "adapter_version": "mock", "prompt_snapshot": f"并发测试 {capability}",
        "params": {"sleep": 0.01}, "input_refs": [], "priority": priority,
        "created_by": user_id,
    })


@pytest.fixture
def queue(fresh_project, people, clean_queue):
    pid = fresh_project("editor")
    return {"pid": pid, "uid": people["editor"]["id"]}


def _finish(job_id: int, wid: str) -> None:
    job_repo.fail(job_id, wid, "test_done", "测试收尾", None, None, 1)


def test_资源类映射():
    assert resource_class("video", "mock") == "video"
    assert resource_class("tts") == "audio"
    assert resource_class("music", "mock") == "audio"
    assert resource_class("video", "ffmpeg") == "compose"


def test_默认全局一_第二条要等第一条收尾(queue):
    first = _job(queue["pid"], queue["uid"], capability="text")
    second = _job(queue["pid"], queue["uid"], capability="image")
    got = job_repo.claim_next("e1-default", 60)
    assert got is not None and got["id"] == first["id"]
    assert job_repo.claim_next("e1-default", 60) is None      # 全局 1，另一类也不领
    _finish(first["id"], "e1-default")
    got = job_repo.claim_next("e1-default", 60)
    assert got is not None and got["id"] == second["id"]
    _finish(second["id"], "e1-default")


def test_抬了全局上限后不同资源类可以并行(queue):
    limits = {"global": 3, "per": {"text": 1, "image": 1, "video": 1,
                                   "audio": 1, "compose": 1}}
    a = _job(queue["pid"], queue["uid"], capability="text")
    b = _job(queue["pid"], queue["uid"], capability="image")
    c = _job(queue["pid"], queue["uid"], capability="text")
    one = job_repo.claim_next("e1-a", 60, limits=limits)
    two = job_repo.claim_next("e1-b", 60, limits=limits)
    assert {one["id"], two["id"]} == {a["id"], b["id"]}       # 两类各走一条
    assert job_repo.claim_next("e1-c", 60, limits=limits) is None   # text 已满
    for row, wid in ((one, "e1-a"), (two, "e1-b")):
        _finish(row["id"], wid)
    got = job_repo.claim_next("e1-d", 60, limits=limits)
    assert got is not None and got["id"] == c["id"]
    _finish(got["id"], "e1-d")


def test_视频类仍按格数封顶(queue):
    limits = {"global": 9, "per": {"video": 1}}
    a = _job(queue["pid"], queue["uid"], capability="video")
    _job(queue["pid"], queue["uid"], capability="video")
    one = job_repo.claim_next("e1-v1", 60, limits=limits)
    assert one["id"] == a["id"]
    assert job_repo.claim_next("e1-v2", 60, limits=limits) is None
    _finish(one["id"], "e1-v1")


def test_成片单独占一类不与视频抢(queue):
    limits = {"global": 9, "per": {"video": 1, "compose": 1}}
    v = _job(queue["pid"], queue["uid"], capability="video")
    f = _job(queue["pid"], queue["uid"], capability="video",
             provider="ffmpeg")
    one = job_repo.claim_next("e1-v", 60, limits=limits)
    two = job_repo.claim_next("e1-f", 60, limits=limits)
    assert (one["id"], two["id"]) == (v["id"], f["id"])
    # 终态写入带 `AND worker_id = ?` 归属守卫：谁领的就得由谁收尾，
    # 两行都用同一个临时 wid 现在会被明确判成「归属丢了」。
    for row, wid in ((one, "e1-v"), (two, "e1-f")):
        _finish(row["id"], wid)


def test_两个worker同时领只有一条拿到(queue):
    job = _job(queue["pid"], queue["uid"], capability="text")
    limits = {"global": 4, "per": {"text": 1}}

    def grab(wid: str):
        return job_repo.claim_next(wid, 60, limits=limits)

    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(grab, ["e1-race-1", "e1-race-2"]))
    got = [r["id"] for r in rows if r is not None]
    assert got == [job["id"]]
    # 收尾要用**真的赢了那一把的 wid**：`pool.map` 保序，rows[0] 对应
    # e1-race-1——写死 "e1-race-1" 是把竞态赌成固定结果，谁先抢到随调度，
    # 约四成由 race-2 赢，终态归属守卫（正确地）拒掉假赢家。
    winner = "e1-race-1" if rows[0] is not None else "e1-race-2"
    _finish(job["id"], winner)


def test_心跳带资源占用():
    """`worker_node.resources_json` 不是装饰：面板要靠它回答"还要不要再开一个 worker"。

    读数只保证**形状与口径**，不保证具体数值——数值随机器走，写死反而会让
    测试在别的机器上假红。
    """
    sample = worker._node_resources()
    for key in ("cores", "load1", "cpu_pct", "rss_peak_mb",
                "disk_free_gb", "disk_total_gb"):
        assert key in sample, key
    assert isinstance(sample["cpu_pct"], (int, float))
    assert sample["rss_peak_mb"] > 0            # 进程自己总要占点内存；0 说明单位搞错了
    assert sample["disk_total_gb"] > 0

    # 第二次采样是"这两次心跳之间"的占用，不能把整个生命周期的均值拖回来
    time.sleep(0.6)
    again = worker._node_resources()
    assert 0.0 <= again["cpu_pct"] < 100.0 * (os.cpu_count() or 1)

    job_repo.heartbeat("e1-res-1", 999, None, "test",
                       limits={"global": 2, "per": {}}, resources=sample)
    rows = {w["worker_id"]: w for w in job_repo.workers(online_seconds=60)}
    assert rows["e1-res-1"]["resources"]["disk_total_gb"] == sample["disk_total_gb"]
    with get_conn() as conn:
        conn.execute("UPDATE worker_node SET heartbeat_at = "
                     "datetime('now','localtime','-1 day') "
                     "WHERE worker_id = 'e1-res-1'")


def test_心跳能列出多个worker与各自上限(as_role):
    limits = {"global": 2, "per": {"video": 1, "image": 1}}
    job_repo.heartbeat("e1-node-a", 111, None, "test", limits=limits)
    job_repo.heartbeat("e1-node-b", 222, None, "test",
                       limits={"global": 1, "per": {}})
    body = as_role("viewer").get("/api/worker/status").json()
    assert body["online"] is True
    ids = {w["worker_id"]: w for w in body["workers"]}
    assert {"e1-node-a", "e1-node-b"} <= set(ids)
    assert ids["e1-node-a"]["limits"]["global"] == 2
    assert ids["e1-node-a"]["pid"] == 111
    assert body["queue"]["by_resource"]["video"] == {"queued": 0, "running": 0}
    # 收尾：把这两个临时进程标旧，后面"离线"类断言不被它们影响
    with get_conn() as conn:
        conn.execute("UPDATE worker_node SET heartbeat_at = "
                     "datetime('now','localtime','-1 day') "
                     "WHERE worker_id LIKE 'e1-node-%'")


def test_重型作业取消请求未收尾时其他worker不能提前领取(queue):
    first = _job(queue["pid"], queue["uid"], capability="video")
    second = _job(queue["pid"], queue["uid"], capability="video")
    assert job_repo.claim_next("cancel-owner", 60)["id"] == first["id"]
    job_repo.set_running(first["id"], "cancel-owner")
    job_repo.request_cancel(first["id"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda wid: job_repo.claim_next(wid, 60),
                                ["cancel-contender-1", "cancel-contender-2"]))
    assert len(results) == 2
    assert results == [None, None]
    job_repo.cancelled(first["id"], "cancel-owner")
    assert job_repo.claim_next("after-cancel", 60)["id"] == second["id"]
    _finish(second["id"], "after-cancel")


def test_空队列和有效租约轮询不争写锁(queue, monkeypatch):
    job = _job(queue["pid"], queue["uid"])
    assert job_repo.claim_next("poll-owner", 60)["id"] == job["id"]
    connect = db._connect

    def no_wait_connect():
        conn = connect()
        conn.execute("PRAGMA busy_timeout=0")
        return conn

    with get_conn() as writer:
        writer.execute("BEGIN IMMEDIATE")
        monkeypatch.setattr(db, "_connect", no_wait_connect)
        assert job_repo.claim_next("poll-other", 60) is None
        assert job_repo.recover_stale() == {"failed": 0, "cancelled": 0, "needs_attention": 0}
        # 新增的过期租约在提交后仍必须被下一轮恢复。
        writer.execute("UPDATE job SET lease_until = NULL WHERE id = ?", (job["id"],))
    assert job_repo.recover_stale() == {"failed": 1, "cancelled": 0, "needs_attention": 0}
    assert job_repo.get(job["id"])["error_code"] == "worker_lost"


def test_续租心跳保留上次资源并支持显式更新(queue):
    job = _job(queue["pid"], queue["uid"])
    worker_id = "poll-test:2345:heartbeat"
    job_repo.heartbeat(worker_id, 2345, None, "v1",
                       limits={"global": 2, "per": {"text": 1}},
                       resources={"cores": 8, "rss_peak_mb": 512})
    try:
        job_repo.heartbeat(worker_id, 2345, job["id"], "v1")
        node = job_repo.workers(20)[0]
        assert node["current_job_id"] == job["id"]
        assert node["limits"] == {"global": 2, "per": {"text": 1}}
        assert node["resources"] == {"cores": 8, "rss_peak_mb": 512}

        job_repo.heartbeat(worker_id, 2345, None, "v1", limits={"global": 3}, resources={})
        node = job_repo.workers(20)[0]
        assert node["current_job_id"] is None
        assert node["limits"] == {"global": 3} and node["resources"] == {}
    finally:
        job_repo.mark_offline(worker_id=worker_id)
        job_repo.request_cancel(job["id"])


def test_worker_status_共享计数与作业明细分别鉴权(queue, as_role, fresh_project, monkeypatch):
    from repositories.users import users

    owned = _job(queue["pid"], queue["uid"], capability="text")
    hidden = _job(fresh_project("admin"), as_role.id("admin"), capability="image")
    limits = {"global": 2}
    assert job_repo.claim_next("poll-owned", 60, limits)["id"] == owned["id"]
    assert job_repo.claim_next("poll-hidden", 60, limits)["id"] == hidden["id"]
    for job, wid, pid in ((owned, "poll-owned", 8761), (hidden, "poll-hidden", 8762)):
        job_repo.heartbeat(wid, pid, job["id"], "test")

    try:
        path = "/api/worker/status"
        editor = as_role("editor").get(path).json()
        assert editor["queue"]["running"] == 2
        assert editor["current_job_id"] == owned["id"]
        assert [row["id"] for row in editor["running_jobs"]] == [owned["id"]]
        assert {node["worker_id"]: node["current_job_id"] for node in editor["workers"]} == {
            "poll-owned": owned["id"], "poll-hidden": None,
        }

        admin_client = as_role("admin")
        admin = admin_client.get(path).json()
        assert {row["id"] for row in admin["running_jobs"]} == {owned["id"], hidden["id"]}
        assert admin["current_job_id"] == hidden["id"]

        permissions_for = users.permissions_for
        monkeypatch.setattr(users, "permissions_for", lambda user: permissions_for(user) - {"job:read"})
        restricted = admin_client.get(path).json()
        assert restricted["online"] and restricted["queue"]["running"] == 2
        assert restricted["running_jobs"] == [] and restricted["current_job_id"] is None
        assert all(node["current_job_id"] is None for node in restricted["workers"])
    finally:
        for job, wid in ((owned, "poll-owned"), (hidden, "poll-hidden")):
            _finish(job["id"], wid)
            job_repo.mark_offline(worker_id=wid)


def test_worker_status_资源分桶与总数取自同一快照(queue, as_role, monkeypatch):
    job = _job(queue["pid"], queue["uid"])
    get_resources = job_repo.queue_by_resource

    def after_cancel(*args, **kwargs):
        # 在读完总数后，从另一条连接提交取消。
        job_repo.request_cancel(job["id"])
        return get_resources(*args, **kwargs)

    client = as_role("admin")
    with monkeypatch.context() as patch:
        patch.setattr(job_repo, "queue_by_resource", after_cancel)
        before = client.get("/api/worker/status").json()
    assert before["queue"]["queued"] == before["queue"]["by_resource"]["text"]["queued"] == 1
    after = client.get("/api/worker/status").json()
    assert after["queue"]["queued"] == after["queue"]["by_resource"]["text"]["queued"] == 0


def test_模型目录只读取在途计数且包含无主作业(queue, as_role, monkeypatch):
    running = _job(queue["pid"], queue["uid"])
    orphan = _job(queue["pid"], queue["uid"], capability="image")
    assert job_repo.claim_next("catalog-count", 60)["id"] == running["id"]
    with get_conn() as conn:
        conn.execute("UPDATE job SET project_id = NULL WHERE id = ?", (orphan["id"],))

    def full_health(*args, **kwargs):
        pytest.fail("目录计数不应读取历史汇总、租约和日志")

    try:
        monkeypatch.setattr(job_repo, "queue_health", full_health)
        response = as_role("admin").get("/api/models/stats")
        assert response.status_code == 200
        assert (response.json()["queued"], response.json()["running"]) == (1, 1)
    finally:
        _finish(running["id"], "catalog-count")
        job_repo.request_cancel(orphan["id"])


@pytest.mark.parametrize("video_cap,expected", [
    (1, ["video", "image", "text"]),
    (2, ["video", "video", "image"]),
])
def test_partial_limits_match_estimator_and_claim(queue, monkeypatch, video_cap, expected):
    import config
    import concurrency_plan as cp

    caps = dict.fromkeys(config.RESOURCE_CLASSES, 1)
    caps["video"] = video_cap
    monkeypatch.setattr(config, "WORKER_MAX_PER_RESOURCE", caps)
    limits = {"global": 3, "per": {"audio": 0}}
    for kind in ("video", "video", "video", "image", "text"):
        _job(queue["pid"], queue["uid"], capability=kind)
    plan = cp.assess(limits=limits, rows=[], total_mb=16384)
    assert plan["per"] == {**caps, "audio": 0}
    claimed = [job_repo.claim_next(f"defaults-{i}", 60, limits) for i in range(3)]
    assert [job["capability"] for job in claimed] == expected
    assert job_repo.claim_next("defaults-extra", 60, limits) is None
