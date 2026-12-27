"""项目生产工作台（0037）：上下文、镜头设定五栏、九阶段进度与下一步任务。

要守住的三句话，逐条钉死：

1. **上下文不是权限**。`/api/context` 只存"上次站在哪一集"，读写都要过可见性；
   看不见的项目一律 404，集不属于项目是 422，项目被删/被移出后 GET 当场作废——
   不能让人顺着旧上下文读到别人的镜头计数。
2. **镜头设定五栏不进源版本指纹**。补填一个景别不该让这一镜已经签过字的产物判过期；
   这条一旦被改坏，代价是整集签字集体失效，所以必须有用例钉着。
3. **工作台的数字全部现算，且没接线的东西不给动作**。音频阶段可以显示"需要处理"，
   但不能进"下一步任务"——`runners.build()` 里没有 tts/music 分支，
   给一个点了必失败的按钮比不写这一阶段更糟。
"""

import jobfiles
import production
import services
from repositories.content import shots
from repositories.reviews import reviews
from repositories.jobs import jobs as job_repo
from repositories.projects import projects as project_repo

# ---------------------------------------------------------------- 建数据


def _episode(client, pid, title="第 1 集"):
    r = client.post(f"/api/projects/{pid}/episodes", json={"title": title})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _shot(client, eid, summary="一镜", **extra):
    body = {"summary": summary, "prompt": "镜头提示词", "duration": 5,
            "asset_ids": [], **extra}
    r = client.post(f"/api/episodes/{eid}/shots", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _succeeded_video_job(pid, eid, sid, provider="fastmetal",
                         model="fastmetal-1.3b-qad"):
    """一条成功的本地视频作业，挂在具体镜头上——工作台数"几镜有片"就靠它。"""
    row = job_repo.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": provider, "model_code": model,
        "adapter_version": "test", "prompt_snapshot": "工作台用", "params": {},
        "input_refs": []})
    claimed = job_repo.claim_next("pc-worker", 60)
    assert claimed is not None and claimed["id"] == row["id"]
    _logs, outputs = jobfiles.ensure_dirs(row["id"])
    target = outputs / "out.mp4"
    target.write_bytes(b"fake-video-bytes")
    job_repo.succeed(row["id"], "pc-worker", "", [jobfiles.relative(target)], 1)
    return job_repo.get(row["id"])


# ---------------------------------------------------------------- 0037 地基


def test_迁移0037_建上下文表并给镜头加五栏(app):
    from db import get_conn
    with get_conn() as conn:
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(shot)")]
    assert "user_context" in tables
    for name in ("shot_size", "camera_move", "aspect", "style", "negative_prompt"):
        assert name in cols, f"shot 缺列 {name}"


def test_镜头设定五栏往返(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    created = _shot(c, eid, shot_size="特写", camera_move="推",
                    aspect="16:9", style="平涂赛璐璐",
                    negative_prompt="多余手指")
    assert created["shot_size"] == "特写"
    assert created["camera_move"] == "推"
    assert created["aspect"] == "16:9"
    assert created["style"] == "平涂赛璐璐"
    assert created["negative_prompt"] == "多余手指"
    again = c.put(f"/api/shots/{created['id']}", json={
        "summary": "一镜", "prompt": "镜头提示词", "duration": 5, "asset_ids": [],
        "shot_size": "中景", "camera_move": "", "aspect": "16:9",
        "style": "平涂赛璐璐", "negative_prompt": ""}).json()
    assert again["shot_size"] == "中景"
    assert again["camera_move"] == ""
    assert again["negative_prompt"] == ""


def test_补填景别不让已签产物判过期(as_role, fresh_project):
    """源版本指纹只认内容／提示词／时长／引用资产／形态。

    这条如果被改坏，代价是"填一个景别 → 整集签字失效"，
    所以钉死在指纹上，而不是靠界面记得别乱填。
    """
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    sid = _shot(c, eid)["id"]
    row = shots.get(sid)
    before = services.shot_source_version(row)
    c.put(f"/api/shots/{sid}", json={
        "summary": "一镜", "prompt": "镜头提示词", "duration": 5, "asset_ids": [],
        "shot_size": "全景", "camera_move": "摇", "aspect": "4:3",
        "style": "厚涂", "negative_prompt": "模糊"})
    after = services.shot_source_version(shots.get(sid))
    assert before == after, "镜头设定五栏不该进源版本指纹"
    # 但改了提示词就必须变——证明这不是"指纹坏了所以永远不变"
    c.put(f"/api/shots/{sid}", json={
        "summary": "一镜", "prompt": "换了提示词", "duration": 5, "asset_ids": []})
    assert services.shot_source_version(shots.get(sid)) != before


# ---------------------------------------------------------------- 上下文


def test_上下文往返与可见性闸(as_role, people, fresh_project):
    editor = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(editor, pid)
    assert editor.put("/api/context", json={"project_id": pid,
                                            "episode_id": eid}).status_code == 200
    got = editor.get("/api/context").json()
    assert got == {"project_id": pid, "episode_id": eid}

    outsider = as_role("outsider")
    # 别人的项目：连"它存在"都不说
    assert outsider.put("/api/context", json={"project_id": pid,
                                              "episode_id": None}).status_code == 404
    # 集不属于这个项目：422，说人话
    other = fresh_project("editor")
    r = editor.put("/api/context", json={"project_id": other, "episode_id": eid})
    assert r.status_code == 422 and "不属于该项目" in r.json()["detail"]


def test_项目没了上下文跟着作废(as_role, fresh_project):
    """删项目要管理员（`project:delete` 只授 admin），所以这条用 admin 的项目。

    上下文里留着一个看不见/已删除的项目 id 是最坏的一种"缓存"：
    工作台会拿着它去算数字，接口 404，界面就变成"打开工作台就报错"。
    """
    admin = as_role("admin")
    pid = fresh_project("admin")
    eid = _episode(admin, pid)
    admin.put("/api/context", json={"project_id": pid, "episode_id": eid})
    name = project_repo.get(pid)["name"]
    assert admin.delete(f"/api/projects/{pid}?confirm={name}").status_code == 204
    cleared = admin.get("/api/context").json()
    # `user_context.project_id` 是 ON DELETE SET NULL：项目没了，上下文自己就空了，
    # 不会留下一个"看得见 id、算不出数字"的悬空引用。集那一列同理。
    assert cleared["project_id"] is None and cleared["episode_id"] is None


def test_上下文清空是合法操作(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    c.put("/api/context", json={"project_id": pid, "episode_id": None})
    assert c.put("/api/context", json={"project_id": None,
                                       "episode_id": None}).status_code == 200
    assert c.get("/api/context").json()["project_id"] is None


# ---------------------------------------------------------------- 九阶段


def test_剧本阶段按中文文稿类型提示(as_role, fresh_project):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    services.create_document(pid, eid, "script", "第一集", "渡口起雾。", "editor")
    board = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["board"]
    script = next(s for s in board["stages"] if s["key"] == "script")
    assert script["note"] == "剧本 1"
    assert script["done"] == script["total"] == 1


def test_生产总览九阶段与数字一致(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    s1 = _shot(c, eid, "第一镜")
    # 第二镜**故意不给作业**：这一条要验的是"没有产物的镜头"在统计里怎么算，
    # 所以它必须存在且空白（s2 只在下面按数量断言里出现）。
    _s2 = _shot(c, eid, "第二镜")
    _succeeded_video_job(pid, eid, s1["id"])

    body = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()
    stages = {s["key"]: s for s in body["board"]["stages"]}
    assert [s["key"] for s in body["board"]["stages"]] == [
        "script", "parse", "assets", "storyboard", "video",
        "audio", "review", "compose", "deliver"], "九阶段顺序与键名是界面契约"
    assert stages["storyboard"]["total"] == 2
    assert stages["video"]["total"] == 2
    assert stages["video"]["done"] == 1
    # 有产物但没签字 → 审核阶段就是待办，数字要能对上
    assert stages["review"]["total"] == 1
    assert stages["review"]["pending"] == 1
    assert stages["compose"]["status"] == production.PENDING
    assert body["overview"]["episodes"] == 1
    # 接口把阶段定义也带出来，界面就不必在 JS 里再抄一份键名与顺序
    assert [s["key"] for s in body["stages"]] == [s["key"] for s in production.STAGES]


def test_下一步任务来自真实缺口且不含未接线的音频(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    sid = _shot(c, eid)["id"]

    tasks = c.get(f"/api/projects/{pid}/production?episode_id={eid}"
                  ).json()["board"]["next_tasks"]
    keys = {t["stage"] for t in tasks}
    assert "storyboard" in keys or "video" in keys, "有缺口就该给下一步"
    assert "audio" not in keys, "配音执行器没接线，不该把人往那儿指"

    # 全做完不该编出一条任务：签字＋成片都齐时，任务清单只该剩真实缺口
    _succeeded_video_job(pid, eid, sid)
    from repositories.reviews import reviews
    job = job_repo.latest_succeeded_videos_by_shot(eid)[sid]
    reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job["id"],
                        gate_id=None, base_version=services.artifact_version(job), anchor="artifact",
                        decision="approved", note="测试签字",
                        user_id=people_id(c))
    after = c.get(f"/api/projects/{pid}/production?episode_id={eid}"
                  ).json()["board"]["stages"]
    review = next(s for s in after if s["key"] == "review")
    assert review["pending"] == 0 and review["status"] == production.DONE


def people_id(client) -> int:
    """从会话里拿当前用户 id：签字要写 signed_by，测试不硬编 people 表。"""
    return client.get("/api/auth/me").json()["user"]["id"]


def test_工作台是只读的(as_role, fresh_project):
    """打开工作台不许改任何状态——它是"看"，不是"做"。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    _shot(c, eid)
    before = _snapshot()
    c.get(f"/api/projects/{pid}/production?episode_id={eid}")
    c.get("/api/context")
    assert _snapshot() == before


def _snapshot() -> dict:
    from db import get_conn
    with get_conn() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
                for t in ("shot", "job", "review_item", "composition",
                          "audio_clip", "user_context")}


# ---------------------------------------------------------------- P2 生产统计


def _video_job(pid, eid, sid, elapsed_ms, encode_s=None, worker="stat-worker",
               fail_with=None):
    """一条本地视频作业，跑到终态；`encode_s` 写进 `adapter_metrics` 模拟冷/热提示词。"""
    row = job_repo.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": "fastmetal", "model_code": "fastmetal-1.3b-qad",
        "adapter_version": "test", "prompt_snapshot": "统计用", "params": {},
        "input_refs": []})
    claimed = job_repo.claim_next(worker, 60)
    assert claimed is not None and claimed["id"] == row["id"]
    _logs, outputs = jobfiles.ensure_dirs(row["id"])
    target = outputs / "out.mp4"
    target.write_bytes(b"fake-video-bytes")
    if fail_with:
        job_repo.fail(row["id"], worker, fail_with, "验收用的失败", None)
        return job_repo.get(row["id"])
    resources = {"adapter_metrics": {"prompt_encode_s": encode_s}} if encode_s is not None else None
    job_repo.succeed(row["id"], worker, "", [jobfiles.relative(target)],
                     elapsed_ms, resources=resources)
    return job_repo.get(row["id"])


def test_生产统计从HTTP层到得了界面(as_role, fresh_project):
    """统计挂在工作台同一条接口上，所以这条断言必须走 HTTP——
    上一轮 `diagnosis` 就是在 `run_view()` 里在、出了 `response_model` 就没了。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    shot = _shot(c, eid)
    _video_job(pid, eid, shot["id"], 30_000, encode_s=0.007)
    data = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()
    assert "stats" in data, "界面读不到统计，后端算好也没用"
    stats = data["stats"]
    assert stats["jobs_total"] == 1
    assert stats["by_status"]["succeeded"] == 1
    video = stats["by_capability"]["video"]
    assert video["total"] == 1 and video["succeeded"] == 1
    assert video["avg_ms"] == 30_000, "均值只按量得出耗时的条数算"


def test_只有本地视频时工作台与成本账都没有计费金额(as_role, fresh_project):
    """`money.by_currency` 必须等于 `jobs.cost_summary` 的和——
    在工作台里再 SUM 一次就是第二本账，两处迟早对不上。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    shot = _shot(c, eid)
    row = _video_job(pid, eid, shot["id"], 1000, encode_s=0.01)
    cost = job_repo.cost_summary([pid])
    assert cost["rows"] == []
    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    assert stats["money"]["by_currency"] == {}
    assert stats["money"]["cost_scope"].startswith("与成本账同一条")
    assert row["status"] == "succeeded"


def test_原因分布用的是异常目录的中文名(as_role, fresh_project):
    """「驳回都集中在哪一类」是质量分析最有用的一栏，但码表不能再抄一遍：
    标签只从 `error_catalog` 取。"""
    import error_catalog

    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    shot = _shot(c, eid)
    _video_job(pid, eid, shot["id"], 500, fail_with="run_timeout")
    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    codes = {row["error_code"]: row for row in stats["top_error_codes"]}
    assert "run_timeout" in codes
    assert codes["run_timeout"]["n"] == 1
    assert codes["run_timeout"]["label"] == error_catalog.lookup("run_timeout")["label"]
    assert stats["by_status"]["failed"] == 1


def test_冷热带提示词的耗时分开算(as_role, fresh_project):
    """本机实测：同一条提示词第二次编码 0.007s，全新的提示词 82s（UMT5 那一次）。
    均值把这个差吞掉，排产就会低估一集新提示词的真实耗时——所以两边分开给。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    s1, s2, s3 = (_shot(c, eid, "一"), _shot(c, eid, "二"), _shot(c, eid, "三"))
    _video_job(pid, eid, s1["id"], 112_000, encode_s=82.0)
    _video_job(pid, eid, s2["id"], 31_000, encode_s=0.007)
    _video_job(pid, eid, s3["id"], 33_000, encode_s=0.007)
    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    est = stats["estimate"]
    assert est["cold_prompt_count"] == 1 and est["warm_prompt_count"] == 2
    assert est["cold_extra_ms"] > 70_000, "新提示词多出来的编码时间要量得出量级"
    assert est["sample_jobs"] == 3 and est["remaining_shots"] == 0
    assert est["minutes_if_all_new_prompts"] is None, "没有待跑镜头时不给上界"


def test_没有已完成作业时不给推算值(as_role, fresh_project):
    """这一条是防"编一个数"：没有样本就不能显示「还要 45 分钟」这种话。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    _shot(c, eid)
    _shot(c, eid)
    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    est = stats["estimate"]
    assert est["remaining_shots"] == 2
    assert est["minutes"] is None and est["sample_jobs"] == 0
    assert "还没有已完成的视频作业" in est["basis"]
    # 算不出来的两件事必须自己说清楚，而不是缺省不显示
    assert any("质量标准" in item for item in stats["not_computed"])
    assert any("不补位" in item or "MC1" in item for item in stats["not_computed"])


# ---------------------------------------------------------------- P2 协作读数


def _authored_job(pid, eid, sid, *, author, elapsed_ms=1000):
    """一条指定提交人的成功作业（`created_by` 是这张表唯一的归属事实）。"""
    row = job_repo.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": "mock", "model_code": "mock-1", "adapter_version": "test",
        "prompt_snapshot": "协作读数", "params": {}, "input_refs": [],
        "created_by": author})
    worker = f"team-{author}"
    assert job_repo.claim_next(worker, 60)["id"] == row["id"]
    _logs, outputs = jobfiles.ensure_dirs(row["id"])
    target = outputs / "out.mp4"
    target.write_bytes(b"fake-video-bytes")
    job_repo.succeed(row["id"], worker, "", [jobfiles.relative(target)], elapsed_ms)
    return job_repo.get(row["id"])


def test_协作读数只数提交与签字不排产量(as_role, people, fresh_project):
    """两个限制必须跟着数字一起出现：作业条数≠产量，签得少≠质量差。

    平台能查到的只有 `job.created_by` 与 `review_item.signed_by` 这类弱引用
    （设计稿 §8 明写不做操作审计），所以这里既不给"完成率"也不给排名。
    """
    import pytest  # noqa: F401  （与文件其余部分一致：不需要 client 也能跑）

    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    s1, s2 = _shot(c, eid, "一"), _shot(c, eid, "二")
    editor = people["editor"]["id"]
    admin = people["admin"]["id"]
    j1 = _authored_job(pid, eid, s1["id"], author=editor, elapsed_ms=30_000)
    _authored_job(pid, eid, s2["id"], author=admin, elapsed_ms=60_000)

    admin_client = as_role("admin")
    anchors = admin_client.get(f"/api/jobs/{j1['id']}/review").json()["anchors"]
    # `anchors` 是锚点字符串清单（`artifact` 或 `artifact:<下标>`），不是对象清单
    admin_client.post(f"/api/jobs/{j1['id']}/review-sign", json={
        "anchor": anchors[0] if anchors else "artifact",
        "decision": "approved", "note": "协作读数用例"})

    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    team = stats["team"]
    by_user = {m["user_id"]: m for m in team["members"]}
    assert by_user[editor]["submitted"] == 1 and by_user[editor]["succeeded"] == 1
    assert by_user[editor]["busy_ms"] == 30_000
    assert by_user[admin]["submitted"] == 1
    assert by_user[admin]["signs"].get("approved") == 1
    assert by_user[editor]["signs"] == {}
    # 边界：这一栏不合成比率、不排名，也不给"绩效"字段
    joined = str(team)
    assert "rate" not in joined and "rank" not in joined
    assert any("不等于产量" in x for x in team["caveats"])
    assert any("操作审计" in x for x in team["caveats"])


def test_没人做过任何事时不给空表格(as_role, fresh_project):
    """零成员比摆一张空表更诚实：统计那一栏没有读数就说明白。"""
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    stats = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["stats"]
    assert stats["team"]["members"] == []
    assert stats["jobs_total"] == 0


def test_资产影响按批量读_回库次数不随引用镜头数增长(as_role, fresh_project, monkeypatch):
    """规模基准（600 资产／1 500 镜头那一档）量到的一条真缺陷，在这儿钉住。

    `asset_impact` 原来在循环里逐条 `shots.get()` 与 `reviews.signs()`：
    引用镜头从 25 涨到 75 时，同一条读路径的回库从 18 涨到 54。
    改成"循环外两次 IN 批量"之后，这条用例不许再看见逐条调用——
    断言写的是**调用次数**而不是结果对不对，因为结果两种写法都对，
    只有次数能证明这条路径在几百镜时还站得住。
    """
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    aid = c.post(f"/api/projects/{pid}/assets", json={
        "kind": "character", "name": "阿昭", "summary": "",
        "consistency_prompt": "黑发、灰袍", "aliases": [], "tags": [],
        "scope": "project"}).json()["id"]
    shot_ids = [_shot(c, eid, f"第 {i + 1} 镜", asset_ids=[aid])["id"]
                for i in range(20)]
    for sid in shot_ids[:10]:          # 一半有产物：签字那一档也要真被批量读到
        _succeeded_video_job(pid, eid, sid)

    seen = {"per_get": 0, "per_signs": 0, "batch_shots": 0, "batch_signs": 0}
    orig_get, orig_signs = shots.get, reviews.signs
    orig_many, orig_sb = shots.get_many, reviews.signs_by_targets
    monkeypatch.setattr(shots, "get", lambda i: (
        seen.__setitem__("per_get", seen["per_get"] + 1), orig_get(i))[1])
    monkeypatch.setattr(reviews, "signs", lambda *a, **k: (
        seen.__setitem__("per_signs", seen["per_signs"] + 1), orig_signs(*a, **k))[1])
    monkeypatch.setattr(shots, "get_many", lambda ids: (
        seen.__setitem__("batch_shots", seen["batch_shots"] + 1), orig_many(ids))[1])
    monkeypatch.setattr(reviews, "signs_by_targets", lambda kind, ids: (
        seen.__setitem__("batch_signs", seen["batch_signs"] + 1),
        orig_sb(kind, ids))[1])

    out = production.asset_impact(aid)
    assert out["counts"]["referencing"] == 20
    assert out["counts"]["never_generated"] == 10
    assert seen["batch_shots"] == 1 and seen["batch_signs"] == 1, seen
    assert seen["per_get"] == 0 and seen["per_signs"] == 0, (
        f"循环里又逐条回库了：{seen}")


def _measure_selects(monkeypatch, operation):
    """只计同步调用链的真实 SQL，排除并发的队列守护等独立线程。"""
    import threading

    import db
    owner = threading.current_thread()
    original = db._connect
    statements = []
    def connect():
        conn = original()
        if threading.current_thread() is not owner:
            return conn
        conn.set_trace_callback(lambda sql: statements.append(sql)
                                if sql.lstrip().upper().startswith(("SELECT", "WITH")) else None)
        return conn
    with monkeypatch.context() as patch:
        patch.setattr(db, "_connect", connect)
        result = operation()
    return result, len(statements)


def test_项目概览查询计数隔离守护检查且不漏业务查询(as_role, fresh_project, clean_queue, monkeypatch):
    """强制守护的队列和通知查询落在计数窗口内，不靠偶发的 15 秒定时器。"""
    from concurrent.futures import ThreadPoolExecutor

    import db
    import worker_daemon
    from repositories.compositions import compositions

    pid = fresh_project("editor")
    eid = _episode(as_role("editor"), pid)
    current = _succeeded_video_job(pid, eid, None)
    compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None,
                        version=1, timeline={}, params={}, job_id=current["id"], created_by=None)

    def overview():
        return production.project_overview(pid)

    def with_background():
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(worker_daemon._notify_state, 0).result(timeout=5)
        return overview()

    def with_extra_read():
        with db.get_conn() as conn:
            conn.execute("WITH probe AS (SELECT 1) SELECT * FROM probe").fetchall()
        return overview()

    first, baseline = _measure_selects(monkeypatch, overview)
    second, background = _measure_selects(monkeypatch, with_background)
    third, extra = _measure_selects(monkeypatch, with_extra_read)
    assert first == second == third
    assert 0 < baseline == background <= 6, (baseline, background)
    assert extra == baseline + 1, (baseline, extra)


def test_项目概览批量汇总保留口径且查询不随集数增长(as_role, fresh_project, clean_queue, monkeypatch):
    from db import get_conn
    from repositories.compositions import compositions
    from repositories.content import episodes
    client = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(client, pid)
    s1, s2 = _shot(client, eid)["id"], _shot(client, eid)["id"]
    def history(episode_id, sid, status, capability="video"):
        # 已存在的历史行：这里测只读聚合，不测 worker 状态机。
        row = job_repo.create({"project_id": pid, "episode_id": episode_id, "shot_id": sid,
                               "capability": capability, "kind": "video_local" if capability == "video" else capability, "execution_mode": "local",
                               "provider_code": "mock", "model_code": "mock-1"})
        with get_conn() as conn:
            conn.execute("UPDATE job SET status = ? WHERE id = ?", (status, row["id"]))
        return row["id"]
    history(eid, s1, "succeeded")
    history(eid, s1, "succeeded")
    history(eid, s1, "failed")  # 新失败不能抹掉已有的成功镜头计数。
    history(eid, s2, "succeeded", "image")
    old = history(eid, None, "succeeded")
    latest = history(eid, None, "failed")
    for version, jid in ((1, old), (2, latest)):
        compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None,
                            version=version, timeline={}, params={}, job_id=jid, created_by=None)
    me = client.get("/api/auth/me").json()["user"]["id"]
    reviews.upsert_sign(project_id=pid, target_kind="job", target_id=old, gate_id=None,
                        base_version="", anchor="old", decision="approved", note="", user_id=me)
    first, small = _measure_selects(monkeypatch, lambda: production.project_overview(pid))
    assert first["per_episode"][0]["videos_succeeded"] == 1
    assert first["per_episode"][0]["composition_versions"] == 2
    assert first["per_episode"][0]["delivered"] is False
    more = [episodes.create(pid, f"第 {i + 2} 集")["id"] for i in range(8)]
    current = _succeeded_video_job(pid, more[0], None)
    jid = current["id"]
    compositions.create(project_id=pid, episode_id=more[0], pipeline_run_id=None,
                        version=1, timeline={}, params={}, job_id=jid, created_by=None)
    reviews.upsert_sign(project_id=pid, target_kind="job", target_id=jid, gate_id=None,
                        base_version=services.artifact_version(current), anchor="artifact",
                        decision="approved", note="", user_id=me)
    second, large = _measure_selects(monkeypatch, lambda: production.project_overview(
        pid, current_episode_id=more[0]))
    assert second["episodes"] == 9 and second["delivered_episodes"] == 1
    assert second["current"]["episode_id"] == more[0]
    for item in second["per_episode"]:
        e = item["episode_id"]
        board = production.episode_board(pid, e)
        assert item["shots"] == board["shots"]
        assert item["videos_succeeded"] == int(e == eid)
        assert item["composition_versions"] == board["counts"]["composition_versions"]
        assert item["delivered"] == bool(board["stages"][-1]["done"])
    assert client.get(f"/api/projects/{pid}/production").json()["overview"]["progress"] == 11.1
    assert small == large and large <= 6, (small, large)


def test_跨集资产影响批量加载源依赖且不缓存变更(fresh_project, clean_queue, monkeypatch):
    from db import get_conn
    from repositories.content import assets, variants, episodes
    pid = fresh_project("editor")
    asset = assets.create(pid, "character", "批量角色", "", "衣着", [], [])
    variant = variants.create(asset_id=asset["id"], variant_type="outfit", name="常服")
    expected = {}
    def add_episode(index):
        eid = episodes.create(pid, f"第 {index} 集")["id"]
        for i in range(2):
            shot = shots.create(eid, "一镜", "提示词", 5, [asset["id"]], [variant["id"]])
            version = services.shot_source_version(shot)
            job = job_repo.create({"project_id": pid, "episode_id": eid, "shot_id": shot["id"],
                                   "capability": "video", "kind": "video_local", "execution_mode": "local",
                                   "provider_code": "mock", "model_code": "mock-1", "source_version": version})
            with get_conn() as conn:
                conn.execute("UPDATE job SET status = 'succeeded' WHERE id = ?", (job["id"],))
                if i:
                    conn.execute("UPDATE shot SET summary = '改过内容' WHERE id = ?", (shot["id"],))
            expected[shot["id"]] = bool(i)
    for i in range(3):
        add_episode(i)
    first, small = _measure_selects(monkeypatch, lambda: production.asset_impact(asset["id"]))
    assert first["counts"]["stale"] == 3
    for i in range(3, 6):
        add_episode(i)
    second, large = _measure_selects(monkeypatch, lambda: production.asset_impact(asset["id"]))
    assert second["counts"]["referencing"] == 12
    assert {s["shot_id"]: s["stale"] for s in second["shots"]} == expected
    assert small == large and large <= 8, (small, large)
    # 下一次请求必须看到形态变化；请求内批量数据不能变成持久缓存。
    with get_conn() as conn:
        conn.execute("UPDATE asset_variant SET prompt = '新的服装' WHERE id = ?", (variant["id"],))
    after = production.asset_impact(asset["id"])
    assert after["counts"]["stale"] == 12
    subset = production.asset_impact(asset["id"], only_shot_ids={next(iter(expected))})
    assert subset["counts"]["referencing"] == 1


def test_先失败后成功不计为失败且解析排队不误报已处置(as_role, fresh_project, clean_queue):
    from db import get_conn
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    s1 = _shot(c, eid)["id"]
    j_fail = job_repo.create({"project_id": pid, "episode_id": eid, "shot_id": s1,
                              "capability": "video", "kind": "video_local",
                              "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1"})
    with get_conn() as conn:
        conn.execute("UPDATE job SET status = 'failed' WHERE id = ?", (j_fail["id"],))
    _succeeded_video_job(pid, eid, s1)
    doc = services.create_document(pid, eid, "script", "第1集", "正文", "editor")["row"]
    j_parse = job_repo.create({"project_id": pid, "episode_id": eid,
                               "capability": "text", "kind": "text",
                               "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1"})
    services.extraction_runs.create_run(
        project_id=pid, doc_id=doc["id"], job_id=j_parse["id"],
        doc_title=doc["title"], base_version="v1", content_hash="h1",
        model_code="mock-1", prompt_version="v1", created_by=None,
    )
    board = production.episode_board(pid, eid)
    stages = {st["key"]: st for st in board["stages"]}
    assert stages["video"]["done"] == 1 and stages["video"]["failed"] == 0
    assert stages["parse"]["status"] == "进行中"
    assert "排队或运行中" in stages["parse"]["note"]


def test_预演独立签字且仅在项目明确选择时交付(as_role, fresh_project, clean_queue):
    from repositories.compositions import compositions
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)

    def add(version, mode, legacy=False):
        job = _succeeded_video_job(pid, eid, None)
        compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None,
                            version=version, timeline={"mode": mode},
                            params={} if legacy else {"mode": mode},
                            job_id=job["id"], created_by=None)
        reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job["id"],
                            gate_id=None, base_version=services.artifact_version(job),
                            anchor="artifact", decision="approved", note="", user_id=people_id(c))
        return jobfiles.artifact_at(job["result_paths_json"], 0)

    def check(delivered, preview=True):
        body = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()
        ep = body["overview"]["per_episode"][0]
        assert ep["delivered"] is delivered
        assert ep["preview_confirmed"] is preview
        assert bool(body["board"]["stages"][-1]["done"]) is delivered
        card = c.get("/api/project-cards", params={"ids": pid}).json()[0]
        assert card["project_id"] == pid and bool(card["delivered"]) is delivered
        if delivered:
            assert card["focus"] == "deliver" and card["episodes"] == 1
        return ep["delivery_mode"]

    add(1, "animatic", legacy=True)
    assert check(False) == "standard"
    url = f"/api/projects/{pid}"
    assert c.put(url, json={"name": "测试", "delivery_mode": "other"}).status_code == 422
    assert c.put(url, json={"name": "测试", "delivery_mode": "animatic"}).status_code == 200
    assert c.put(url, json={"name": "旧客户端保留目标"}).status_code == 200
    assert check(True) == "animatic"
    assert c.put(url, json={"name": "正式", "delivery_mode": "standard"}).status_code == 200
    formal = add(2, "standard")
    preview = add(3, "animatic")
    check(True)
    preview.unlink()
    check(True, False)
    formal.write_bytes(b"replaced")
    check(False, False)


def test_本集按资产和镜头去重并保留原因(as_role, fresh_project):
    from repositories.content import assets
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    aid = assets.create(pid, "character", "阿昭", "", "", [])["id"]
    for _ in range(2):
        _shot(c, eid, asset_ids=[aid])
    _shot(c, eid, prompt="")
    def board():
        data = c.get(f"/api/projects/{pid}/production?episode_id={eid}&include_shot_tasks=true").json()["board"]
        return {s["key"]: s for s in data["stages"]}, data["shot_tasks"]
    stages, tasks = board()
    a = stages["assets"]
    assert (a["total"], a["pending"], a["done"]) == (1, 1, 0)
    assert "2 镜受影响" in a["note"] and "2 类问题" in a["note"]
    assert len(tasks) == 2 and all("一致性提示词" in t["note"] for t in tasks)
    assert (stages["storyboard"]["done"], stages["storyboard"]["pending"]) == (2, 1)
    from db import get_conn
    with get_conn() as conn:
        conn.execute("""UPDATE asset SET ref_images='["img.png"]' WHERE id=?""", (aid,))
        conn.execute("UPDATE shot SET prompt = CASE WHEN seq=1 THEN '' ELSE '提示词' END WHERE episode_id=?", (eid,))
    stages, tasks = board()
    assert (stages["storyboard"]["done"], stages["storyboard"]["pending"]) == (1, 2)
    assert "缺一致性提示词" in stages["assets"]["note"] and "缺参考图" not in stages["assets"]["note"]
    with get_conn() as conn:
        conn.execute("UPDATE asset SET consistency_prompt='青衣' WHERE id=?", (aid,))
    stages, tasks = board()
    assert not tasks and stages["assets"]["pending"] == 0 and stages["assets"]["done"] == 1


def test_返工当版通过清空待办且旧版签字不抵扣(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    sid = _shot(c, eid)["id"]
    def signed_job(decision):
        job = _succeeded_video_job(pid, eid, sid)
        reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job["id"],
                            gate_id=None, base_version=services.artifact_version(job), anchor="artifact",
                            decision=decision, note="", user_id=people_id(c))
        return job
    def check(pending):
        board = production.episode_board(pid, eid, include_shot_tasks=True)
        stage = next(s for s in board["stages"] if s["key"] == "review")
        assert stage["pending"] == board["counts"]["unsigned"] == pending
        assert stage["done"] == 1 - pending
        assert len(board["shot_tasks"]) == pending
    signed_job("approved")
    signed_job("returned")
    check(1)
    job = signed_job("approved")
    check(0)
    jobfiles.artifact_at(job["result_paths_json"], 0).write_bytes(b"new-cut")
    check(1)


def test_交付目标新建即生效且单次请求不重复扫描成片(as_role, clean_queue, monkeypatch):
    from repositories.compositions import compositions
    c = as_role("editor")
    created = c.post("/api/projects", json={"name": "交付故事板", "delivery_mode": "animatic"})
    assert created.status_code == 201 and created.json()["delivery_mode"] == "animatic"
    pid = created.json()["id"]
    eid = _episode(c, pid)
    job = _succeeded_video_job(pid, eid, None)
    compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None, version=1,
                        timeline={}, params={"mode": "animatic"}, job_id=job["id"], created_by=None)
    scans = []
    real = jobfiles.artifacts_many

    def track(paths):
        scans.extend(paths)
        return real(paths)

    monkeypatch.setattr(jobfiles, "artifacts_many", track)
    data = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()
    assert data["overview"]["current"]["delivery_mode"] == "animatic"
    assert not data["overview"]["current"]["delivered"]
    assert scans.count(job["result_paths_json"]) == 1


def test_形态用途缺口与本集阶段指向同一镜(as_role, fresh_project):
    from repositories.content import assets, variants
    from db import get_conn
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    aid = assets.create(pid, "character", "冬梨", "", "白衣", [])["id"]
    vid = variants.create(asset_id=aid, variant_type="outfit", name="常服")["id"]
    with get_conn() as conn:
        conn.execute("""UPDATE asset_variant SET ref_images='["v.png"]' WHERE id=?""", (vid,))
    shot = _shot(c, eid, asset_ids=[aid], variant_ids=[vid],
                 reference_requirements=[{"asset_id": aid, "variant_id": vid, "purpose": "side"}])
    board = production.episode_board(pid, eid, include_shot_tasks=True)
    assert board["stages"][2]["pending"] == 1
    assert board["shot_tasks"] == [{"shot_id": shot["id"], "seq": 1, "group": "assets",
                                    "note": "缺指定用途的参考图"}]
    with get_conn() as conn:
        conn.execute("""UPDATE asset_variant SET image_purposes='{"v.png":"side"}' WHERE id=?""", (vid,))
    board = production.episode_board(pid, eid, include_shot_tasks=True)
    assert board["stages"][2]["pending"] == 0 and not board["shot_tasks"]

def test_全项目阶段去重且切集不改变项目统计(as_role, fresh_project, clean_queue):
    from repositories.content import assets
    c = as_role("editor")
    pid = fresh_project("editor")
    url = f"/api/projects/{pid}/production"
    assert c.get(url + "?include_project_stages=true").json()["project_stages"] == []
    first, second = _episode(c, pid, "开场"), _episode(c, pid, "收尾")
    aid = assets.create(pid, "character", "共享", "", "", [])["id"]
    _shot(c, first, asset_ids=[aid])
    _shot(c, second, asset_ids=[aid])
    _shot(c, second, prompt="")
    other = _episode(c, fresh_project("editor"), "另一个项目")
    _shot(c, other)
    before = c.get("/api/context").json()
    assert c.get(url).json().get("project_stages") is None
    def read(eid):
        res = c.get(url, params={"episode_id": eid, "include_shot_tasks": True, "include_project_stages": True})
        assert res.status_code == 200, res.text
        return res.json()
    one, two = read(first), read(second)
    assert c.get("/api/context").json() == before
    assert one["project_stages"] == two["project_stages"]
    stages = {s["key"]: s for s in one["project_stages"]}
    assert len(stages) == 9
    assert stages["assets"]["total"] == stages["assets"]["pending"] == 1
    assert stages["assets"]["attention_episodes"] == 2
    assert stages["storyboard"]["completed_episodes"] == 1
    assert (stages["storyboard"]["done"], stages["storyboard"]["total"]) == (2, 3)
    assert stages["deliver"]["total"] == 2 and stages["video"]["total"] == 3
    for key, stage in stages.items():
        assert [x["episode_id"] for x in stage["per_episode"]] == [first, second]
        for row, response in zip(stage["per_episode"], (one, two)):
            assert response["board"]["episode_id"] == row["episode_id"]
            single = next(s for s in response["board"]["stages"] if s["key"] == key)
            assert all(row[k] == single[k] for k in ("status", "done", "total", "note", "pending", "failed", "blocked"))
    cross = read(other)
    assert not cross["board"]["stages"] and cross["project_stages"] == one["project_stages"]


def test_全项目九阶段查询批量读取(as_role, fresh_project, clean_queue, monkeypatch):
    from repositories.content import assets
    c = as_role("editor")
    pid = fresh_project("editor")
    url = f"/api/projects/{pid}/production?include_project_stages=true"
    asset = assets.create(pid, "character", "共用角色", "", "", [])["id"]
    _shot(c, _episode(c, pid), asset_ids=[asset])
    c.get(url).raise_for_status()
    def fetch():
        return c.get(url).json()["project_stages"]
    _, small = _measure_selects(monkeypatch, fetch)
    for i in range(2, 13):
        _shot(c, _episode(c, pid, f"第 {i} 集"), asset_ids=[asset])
    stages, large = _measure_selects(monkeypatch, fetch)
    assert len(stages[0]["per_episode"]) == 12
    assert large <= small + 1, (small, large)
