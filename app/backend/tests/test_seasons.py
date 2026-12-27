"""阶段 E-2：整季排产、并发闸门、继续失败集、暂停/取消、权限。

真实调度用的是单集产线那套（create_run／advance_run），这里只验"季"这一层：
  * 一次只按 max_active_runs 起几集，其余等；
  * 继续失败集只重试失败节点，已成功镜头的 Job 与产物不动；
  * 看不见的项目回 404，viewer 能读不能发。
"""
from __future__ import annotations

import uuid


import pipeline
import seasons
import services
import worker
from db import get_conn
from repositories.content import episodes, shots
from repositories.jobs import jobs as job_repo
from repositories.projects import projects as project_repo
from repositories.reviews import reviews
from test_pipeline import FAST, _template, mock_route  # noqa: F401 —— mock_route 是夹具

GATE = {"nodes": [
    {"key": "read_project", "type": "project_input", "depends_on": []},
    {"key": "read_episode", "type": "episode_input", "depends_on": ["read_project"]},
    {"key": "check_shots", "type": "shot_validate", "depends_on": ["read_episode"]},
    {"key": "gate", "type": "human_gate", "depends_on": ["check_shots"]},
]}

GEN = {"nodes": [
    {"key": "read_project", "type": "project_input", "depends_on": []},
    {"key": "read_episode", "type": "episode_input", "depends_on": ["read_project"]},
    {"key": "check_shots", "type": "shot_validate", "depends_on": ["read_episode"]},
    {"key": "keyframe", "type": "image_generate", "depends_on": ["check_shots"],
     "fan_out": "shot", "params": FAST},
    {"key": "check_frame", "type": "artifact_validate", "depends_on": ["keyframe"],
     "fan_out": "shot"},
]}


def _project(people, n_episodes: int = 3, n_shots: int = 1) -> dict:
    pid = project_repo.create(f"整季_{uuid.uuid4().hex[:6]}", "", [],
                              people["editor"]["id"])["id"]
    eps = []
    for index in range(n_episodes):
        eid = episodes.create(pid, f"第 {index + 1} 集")["id"]
        for s in range(n_shots):
            shots.create(eid, f"镜 {s + 1}", f"提示词 {s + 1}", 5.0, [])
        doc = services.create_document(pid, eid, "script", f"第{index + 1}集剧本",
                                       "燧人蹲在洞口。\n", "测试账号")["row"]
        eps.append({"episode_id": eid, "document": doc})
    return {"project_id": pid, "episodes": eps,
            "user_id": people["editor"]["id"]}


def _sign(pid: int, doc, people) -> None:
    version = services.read_content(doc)["version"]
    reviews.upsert_sign(
        project_id=pid, target_kind=reviews.DOCUMENT, target_id=doc["id"],
        gate_id=None, base_version=version, anchor="document",
        decision="approved", note="整季测试签字",
        user_id=people["editor"]["id"])


def _pump(run_id: int, rounds: int = 12) -> dict:
    for _ in range(rounds):
        pipeline.advance_run(run_id)
        while worker.run_once("w-season") is not None:
            pass
    return pipeline.run_view(run_id)


def test_按上限逐集推进并在签字后收口(mock_route, people, clean_queue, monkeypatch):
    setup = _project(people, n_episodes=3)
    tid = _template(GATE)
    body = seasons.create(setup["project_id"], tid, setup["user_id"],
                          max_active_runs=1)
    assert body["max_active_runs"] == 1
    assert body["counts"] == {"total": 3, "completed": 0, "failed": 0,
                              "pending": 2, "running": 1}
    first = next(i for i in body["items"] if i["run_id"])
    others = [i for i in body["items"] if not i["run_id"]]
    assert all(i["status"] == "pending" for i in others)
    assert first["status"] == "waiting_review"

    # 再 tick 也不会多起一集：第一集还没结束
    seasons.tick()
    assert len(seasons.view(body["id"])["items"]) == 3
    assert seasons.view(body["id"])["counts"]["running"] == 1

    # 签掉第一集 → 收口 → tick 自动起第二集
    _sign(setup["project_id"], setup["episodes"][0]["document"], people)
    _pump(first["run_id"])
    seasons.tick()
    body = seasons.view(body["id"])
    assert body["items"][0]["status"] == "completed"
    assert sum(1 for i in body["items"] if i["run_id"]) == 2

    # 暂停：不再起新的；已经起的运行继续按自己的节拍（暂停季≠杀作业）
    second = next(i for i in body["items"] if i["run_id"] and i["status"] == "waiting_review")
    seasons.pause(body["id"])
    _sign(setup["project_id"], setup["episodes"][1]["document"], people)
    _pump(second["run_id"])
    seasons.tick()
    assert sum(1 for i in seasons.view(body["id"])["items"] if i["run_id"]) == 2

    # 恢复 → 起第三集；签完收口
    seasons.resume(body["id"])
    body = seasons.view(body["id"])
    assert sum(1 for i in body["items"] if i["run_id"]) == 3
    third = next(i for i in body["items"] if i["run_id"] and i["status"] == "waiting_review")
    _sign(setup["project_id"], setup["episodes"][2]["document"], people)
    _pump(third["run_id"])
    seasons.tick()
    from pipeline_pkg import views
    from unittest.mock import Mock

    single_retry_lookup = Mock(wraps=views._has_retry)
    monkeypatch.setattr(views, "_has_retry", single_retry_lookup)
    body = seasons.view(body["id"])
    single_retry_lookup.assert_not_called()
    assert body["status"] == "completed", body["status_label"]
    assert body["finished"] is True
    assert body["progress"]["percent"] == 100.0


def test_上限两集时同时起两条运行(mock_route, people, clean_queue):
    setup = _project(people, n_episodes=2)
    body = seasons.create(setup["project_id"], _template(GATE), setup["user_id"],
                          max_active_runs=2)
    runs = [i for i in body["items"] if i["run_id"]]
    assert len(runs) == 2
    assert body["counts"]["running"] == 2


def test_继续失败集只重试失败镜头(mock_route, people, clean_queue):
    """两镜同时排队，第二镜先失败；继续失败集应只补这一镜的新作业，
    第一镜的 Job／产物原样不动。"""
    setup = _project(people, n_episodes=1, n_shots=2)
    tid = _template(GEN)
    body = seasons.create(setup["project_id"], tid, setup["user_id"])
    item = body["items"][0]
    sids = pipeline_repo_shots(setup)
    # 建季时已经派了两条关键帧作业，还没跑；把第二镜那条改成会失败
    run = pipeline.run_view(item["run_id"])
    nodes = {n["node_key"]: n for n in run["nodes"]}
    bad_job = nodes[f"keyframe#s{sids[1]}"]["job_id"]
    good_job = nodes[f"keyframe#s{sids[0]}"]["job_id"]
    with get_conn() as conn:
        conn.execute("UPDATE job SET params_json = ? WHERE id = ?",
                     ('{"sleep": 0.01, "fail": true}', bad_job))
    _pump(item["run_id"])
    run = pipeline.run_view(item["run_id"])
    nodes = {n["node_key"]: n for n in run["nodes"]}
    assert nodes[f"keyframe#s{sids[0]}"]["status"] == "completed"
    assert nodes[f"keyframe#s{sids[1]}"]["status"] == "failed"
    assert nodes[f"check_frame#s{sids[1]}"]["status"] == "blocked"
    before_good = job_repo.get(good_job)
    assert before_good["status"] == "succeeded"
    good_paths = before_good["result_paths_json"]

    seasons.tick()
    body = seasons.view(body["id"])
    assert body["items"][0]["status"] == "failed"
    assert "模拟失败" in body["items"][0]["error_message"]

    # 人把原因修掉（这里改回不失败的参数），继续失败集
    with get_conn() as conn:
        conn.execute("UPDATE job SET params_json = ? WHERE id = ?",
                     ('{"sleep": 0.01}', bad_job))
    out = seasons.retry_failed(body["id"], setup["user_id"])
    assert out["retry"]["nodes"] == 1
    assert out["retry"]["started_runs"] == 0
    # 第一镜没被重做：Job 还是原来那条，产物清单原样
    node1 = pipeline.pipeline_repo.get_node(nodes[f"keyframe#s{sids[0]}"]["id"])
    assert node1["job_id"] == good_job
    assert job_repo.get(good_job)["result_paths_json"] == good_paths
    # 第二镜确实领到了一条新作业（旧作业作为历史保留）
    node2 = pipeline.pipeline_repo.get_node(nodes[f"keyframe#s{sids[1]}"]["id"])
    assert node2["job_id"] != bad_job
    assert job_repo.get(bad_job)["status"] == "failed"
    _pump(item["run_id"])
    run = pipeline.run_view(item["run_id"])
    # 重试过一镜 ⇒ 运行标"完成（有跳过或重试）"，季照同一口径
    assert run["status"] == "completed_with_errors", run["status_label"]
    seasons.tick()
    assert seasons.view(body["id"])["status"] == "completed_with_errors"


def pipeline_repo_shots(setup):
    return [int(row["id"])
            for row in shots.list_by_episode(setup["episodes"][0]["episode_id"])]


def test_批次扫描后已重试过的失败节点不再重复执行(mock_route, people, clean_queue, monkeypatch):
    setup = _project(people, n_episodes=1)
    sid, = pipeline_repo_shots(setup)
    with get_conn() as conn:
        conn.execute("UPDATE shot SET prompt='' WHERE id=?", (sid,))
    body = seasons.create(setup["project_id"], _template(GATE), setup["user_id"])
    run_id = body["items"][0]["run_id"]
    node = next(n for n in pipeline.run_view(run_id)["nodes"] if n["status"] == "failed")
    real_retry = pipeline.retry_node

    def competing_retry(node_id, uid, **options):
        # 整季扫描后、写事务前，另一窗口单独重试并再次失败。
        real_retry(node_id, uid, expected_retry_count=0)
        return real_retry(node_id, uid, **options)

    monkeypatch.setattr(pipeline, "retry_node", competing_retry)
    receipt = seasons.retry_failed(body["id"], setup["user_id"])["retry"]
    assert receipt["nodes"] == 0 and "刷新" in receipt["problems"][0]
    assert pipeline.pipeline_repo.get_node(node["id"])["retry_count"] == 1


def test_取消整季会取消未结束的单集运行(mock_route, people, clean_queue):
    setup = _project(people, n_episodes=2)
    body = seasons.create(setup["project_id"], _template(GATE), setup["user_id"])
    run_id = next(i["run_id"] for i in body["items"] if i["run_id"])
    body = seasons.cancel(body["id"], "验收取消")
    assert body["status"] == "cancelled"
    assert pipeline.run_view(run_id)["status"] == "cancelled"
    seasons.tick()
    assert seasons.view(body["id"])["status"] == "cancelled"


def test_权限与归属(as_role, people, fresh_project, mock_route):  # noqa: F811
    setup = _project(people, n_episodes=1)
    tid = _template(GATE)
    editor = as_role("editor")
    created = editor.post(f"/api/projects/{setup['project_id']}/seasons",
                          json={"template_id": tid})
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert editor.get(f"/api/projects/{setup['project_id']}/seasons").status_code == 200
    assert editor.get(f"/api/seasons/{sid}").status_code == 200

    project_repo.add_member(setup["project_id"], people["viewer"]["id"],
                            people["editor"]["id"])
    viewer = as_role("viewer")
    assert viewer.get(f"/api/seasons/{sid}").status_code == 200
    assert viewer.post(f"/api/seasons/{sid}/pause").status_code == 403

    outsider = as_role("outsider")
    assert outsider.get(f"/api/seasons/{sid}").status_code == 404
    assert outsider.get(f"/api/projects/{setup['project_id']}/seasons").status_code == 404
    assert outsider.post(f"/api/seasons/{sid}/cancel",
                         json={"reason": "x"}).status_code == 404

    # 模板不存在 ⇒ 404；不是自己的集 ⇒ 422
    assert editor.post(f"/api/projects/{setup['project_id']}/seasons",
                       json={"template_id": 999999}).status_code == 404


def test_整季成本按币种分桶_不跨币种相加(mock_route, people, clean_queue):
    """整季的「累计成本」原来是把每条 item 的 micros 直接 `sum()`。

    清单只有 CNY 时它算得对，混入 USD 之后加出来的数既不是人民币也不是美元——
    而同一个返回值里还带着 `currencies`（这一季涉及哪几种币），于是接口一边
    给出无法解释的和、一边给出币种列表，两半各自都对、拼起来自相矛盾。
    前端 `pipeline.js` 曾经只能靠"多币种就不显示数字"绕开，那是把锅停在界面上。

    现在后端按币种分桶（`schemas/costs.py:44` 的 `CostSummaryOut` 早就是这个口径：
    "一种币种一个桶，绝不跨币种相加"），这里钉住三件事：
      * 两种币种时 `by_currency` 两个桶各自是真和；
      * 此时顶层 `cost_micros` 必须是 `None`（不许给假和）；
      * 只有一种币种时 `cost_micros` 照样给真和（不许把正常情况也变成 None）。
    """
    setup = _project(people, n_episodes=1, n_shots=2)
    tid = _template(GEN)
    body = seasons.create(setup["project_id"], tid, setup["user_id"])
    sid = body["id"]
    run_id = next(i["run_id"] for i in body["items"] if i["run_id"])
    _pump(run_id)

    # 这一集跑出来的作业，改两种币种：证明"同一季里混币"是能发生的。
    with get_conn() as conn:
        job_ids = [int(r["job_id"]) for r in conn.execute(
            """SELECT n.job_id FROM season_item i
                 JOIN pipeline_node_run n ON n.run_id = i.pipeline_run_id
                WHERE i.season_id = ? AND n.job_id IS NOT NULL""", (sid,)).fetchall()]
        assert job_ids, "这一集没派出任何作业，测试前提不成立"
        # 两条不同币种（至少两条才谈得上"跨币种"）
        assert len(job_ids) >= 2, f"作业只有 {len(job_ids)} 条，凑不出两种币种"
        for job_id, micros, code in ((job_ids[0], 3_000_000, "CNY"),
                                     (job_ids[1], 2_000_000, "USD")):
            conn.execute("UPDATE job SET cost_micros = ?, currency = ? WHERE id = ?",
                         (micros, code, job_id))

    data = seasons.view(sid)
    cost = data["cost"]
    assert cost["by_currency"] == {"CNY": 3_000_000, "USD": 2_000_000}
    # 关键断言：跨币种时**不许**给出一个和
    assert cost["cost_micros"] is None, (
        f"多币种仍给了假和 {cost['cost_micros']}（3_000_000 CNY + 2_000_000 USD）")
    assert cost["currency"] is None
    assert cost["currencies"] == ["CNY", "USD"]

    # 单币种仍然给真和（别把正常情况也弄成 None）
    with get_conn() as conn:
        conn.execute("UPDATE job SET currency = 'CNY' WHERE id = ?", (job_ids[1],))
    only = seasons.view(sid)["cost"]
    assert only["by_currency"] == {"CNY": 5_000_000}
    assert only["cost_micros"] == 5_000_000
    assert only["currency"] == "CNY"


def test_concurrent_resume_counts_reserved_episode(people, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    setup = _project(people)
    eids = [e["episode_id"] for e in setup["episodes"]]
    repo = seasons.seasons
    sid = repo.create(project_id=setup["project_id"], template_id=_template(GATE), name="并发排产",
                      max_active_runs=1, idempotency_key=None, created_by=setup["user_id"],
                      episode_ids=eids)
    entered, release = Event(), Event()
    real_create = pipeline.create_run
    calls = []

    def create(pid, eid, *args, **kwargs):
        calls.append(eid)
        if len(calls) == 1:
            entered.set()
            assert release.wait(6)
        return real_create(pid, eid, *args, **kwargs)

    monkeypatch.setattr(pipeline, "create_run", create)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(seasons.resume, sid)
        try:
            assert entered.wait(5)
            second = pool.submit(seasons.resume, sid).result(timeout=3)
            assert not second["finished"]
            assert calls == [eids[0]]
        finally:
            release.set()
        assert first.result(timeout=5)["counts"]["running"] == 1
    assert [i["episode_id"] for i in repo.items_for(sid) if i["pipeline_run_id"]] == eids[:1]


def test_expired_season_reservation_recovers_existing_run(people):
    setup = _project(people, n_episodes=2)
    eids = [e["episode_id"] for e in setup["episodes"]]
    repo = seasons.seasons
    tid = _template(GATE)
    sid = repo.create(project_id=setup["project_id"], template_id=tid, name="中断恢复",
                      max_active_runs=1, idempotency_key=None, created_by=setup["user_id"],
                      episode_ids=eids)
    _, item = repo.reserve_next(sid, "old", -5)
    run = pipeline.create_run(setup["project_id"], eids[0], tid, setup["user_id"],
                              idempotency_key=f"season-{sid}-ep{eids[0]}")
    result = seasons.resume(sid)
    assert [i["run_id"] for i in result["items"]] == [run["id"], None]
    assert not repo.settle_reservation(item["id"], "old", None, "过时回写")
    assert not repo.item(item["id"])["error_message"]
