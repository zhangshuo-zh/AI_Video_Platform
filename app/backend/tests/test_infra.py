"""W01 的基础设施与真实行为回归：迁移/备份/引导口令/上传安全/层级/前端出口。

这一份的重点不是"功能多"，而是**每一条都能证伪**：
断言都写具体值或具体集合，不写 `assert r.status_code < 500` 这种永远绿的。
"""
import ast
import re
import uuid

import pytest
from pathlib import Path

from fastapi.testclient import TestClient

import migrate
from db import get_conn
from repositories.users import users as user_repo
from security import hash_password

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "frontend"


# ---------------------------------------------------------------- 迁移与库
def test_库停在最新迁移且外键干净():
    """版本序列必须与 migrations/ 里的文件一一对上。

    这里不写死"到 12 为止"：写死之后每加一条迁移都要记得来改它，
    而忘了改的结果是"新迁移没跑也照样绿"。改成拿目录当基准，
    加迁移的人不需要动这条测试。
    """
    on_disk = sorted(int(p.name.split("_")[0]) for p in (BACKEND / "migrations").glob("*.sql"))
    with get_conn() as conn:
        v = sorted(r["version"] for r in conn.execute("SELECT version FROM schema_version"))
        assert v == on_disk, f"库停在 {v}，磁盘上有 {on_disk}"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"


def test_重复执行迁移是安全的():
    """启动时总会跑一遍 migrate()，跑第二次不能报错也不能重复建表。"""
    before = _table_names()
    migrate.migrate(verbose=False)
    assert _table_names() == before


def _table_names() -> set[str]:
    with get_conn() as conn:
        return {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}


def test_外键检查失败回滚本次迁移的表和版本(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "upgrade.db"
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "9001_parent.sql").write_text("CREATE TABLE parent(id INTEGER PRIMARY KEY);")
    invalid = migrations / "9002_children.sql"
    invalid.write_text("CREATE TABLE child(pid INTEGER REFERENCES parent(id)); INSERT INTO child VALUES (9);")
    monkeypatch.setattr(migrate, "DB_PATH", path)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migrations)

    with pytest.raises(RuntimeError, match="9002_children.sql 外键校验不通过"):
        migrate.migrate(verbose=False)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT version FROM schema_version").fetchall() == [(9001,)]
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='child'").fetchone() is None
    invalid.write_text("CREATE TABLE child(pid INTEGER REFERENCES parent(id)); INSERT INTO child VALUES (NULL);")
    assert migrate.migrate(verbose=False) == 1
    assert migrate.migrate(verbose=False) == 0


# ---------------------------------------------------------------- 备份
def test_备份只留最近五份且带走_sidecar(tmp_path, monkeypatch):
    """老代码用 glob('.bak-*') 数份数，把 -wal/-shm 也当成独立备份：
    于是"保留 5 份"实际只留两三份真备份，而被删备份的 sidecar 永远清不掉。"""
    db = tmp_path / "platform.db"
    import sqlite3
    sqlite3.connect(db).close()
    monkeypatch.setattr(migrate, "DB_PATH", db)

    for i in range(8):                      # 手搓 8 份"已有备份"，含 sidecar
        p = tmp_path / f"platform.db.bak-2026{i:03d}01"
        p.write_bytes(b"x")
        (tmp_path / (p.name + "-wal")).write_bytes(b"")
        (tmp_path / (p.name + "-shm")).write_bytes(b"")

    with sqlite3.connect(db) as conn:
        migrate._backup(conn, verbose=False)

    mains = sorted(p.name for p in tmp_path.glob("platform.db.bak-*")
                   if not p.name.endswith(("-wal", "-shm")))
    assert len(mains) == 5, f"主备份应有 5 份，实得 {len(mains)}：{mains}"
    # 被裁掉的两份（编号最小）连 sidecar 一起消失
    for gone in ("platform.db.bak-202600001", "platform.db.bak-202600101"):
        assert not (tmp_path / gone).exists()
        assert not (tmp_path / (gone + "-wal")).exists()
        assert not (tmp_path / (gone + "-shm")).exists()
    # 留下的备份不该有孤儿 sidecar：每个 sidecar 都要有主文件
    for side in tmp_path.glob("platform.db.bak-*-wal"):
        assert side.with_name(side.name[:-4]).exists(), f"孤儿 sidecar：{side.name}"


# ---------------------------------------------------------------- 引导口令
def test_没给环境变量时口令是随机生成的(monkeypatch):
    """规格 01-7.2-7：口令不得写进提交。原来这里是一个硬编码常量。"""
    from bootstrap import _initial_password
    monkeypatch.delenv("FASTVIDEO_ADMIN_PASSWORD", raising=False)
    pw1, from_env1 = _initial_password()
    pw2, _ = _initial_password()
    assert from_env1 is False
    assert len(pw1) >= 12 and pw1 != pw2, "两次调用应给出不同的随机口令"
    monkeypatch.setenv("FASTVIDEO_ADMIN_PASSWORD", "  给定口令  ")
    pw3, from_env3 = _initial_password()
    assert (pw3, from_env3) == ("给定口令", True), "环境变量优先，且要 trim"


def test_初始口令配置没有固定回退值(monkeypatch):
    import config
    import bootstrap

    for value in (None, "", "  "):
        if value is None:
            monkeypatch.delenv("FASTVIDEO_ADMIN_PASSWORD", raising=False)
        else:
            monkeypatch.setenv("FASTVIDEO_ADMIN_PASSWORD", value)
        assert config.admin_password() == ""
        # 确认实际回退值来自安全随机源，避免依赖变量命名或源码排版。
        with monkeypatch.context() as patch:
            patch.setattr(bootstrap.secrets, "choice", lambda alphabet: alphabet[0])
            first, supplied = bootstrap._initial_password()
            patch.setattr(bootstrap.secrets, "choice", lambda alphabet: alphabet[-1])
            second, supplied_again = bootstrap._initial_password()
        assert not supplied and not supplied_again
        assert first != second and min(len(first), len(second)) >= 12


# ---------------------------------------------------------------- 会话与改密
def test_登录_强制改密_登出这条链是真的(client):
    """新建账号 must_change_password=1 → 登录回该标志 → 改密后旧会话作废、新口令能登。"""
    uname = f"pw_{uuid.uuid4().hex[:8]}"
    pw = "w01-测试口令-123"
    user_repo.create(uname, "改密测试", hash_password(pw), must_change_password=True,
                     role_codes=["viewer"])
    r = client.post("/api/auth/login", json={"username": uname, "password": pw})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["must_change_password"] is True
    token = r.cookies.get("fv_session")

    bad = client.post("/api/auth/login", json={"username": uname, "password": "错的"})
    assert bad.status_code == 401, "错口令不能给 200"

    c = TestClient(__import__("main").app, cookies={"fv_session": token})
    ch = c.post("/api/auth/password", json={"old_password": pw, "new_password": "w01-新口令-456"})
    assert ch.status_code == 200, ch.text
    # 改密后服务端把该用户的会话全作废：拿旧 cookie 再打一次必须 401
    assert c.get("/api/auth/me").status_code == 401, "改密后旧会话应失效"
    again = client.post("/api/auth/login", json={"username": uname, "password": "w01-新口令-456"})
    assert again.status_code == 200, "新口令应能登录"
    assert again.json()["user"]["must_change_password"] is False


def test_未登录取_me_是_401(client):
    assert client.get("/api/auth/me").status_code == 401


# ---------------------------------------------------------------- 层级与归属
def test_超级用户账号在普通用户接口里只读(as_role):
    """`_guard_target` 的两条拦截：超管一律 422 明说"不可改"，比调用者层级高的 404。

    实测下来只有 422 这条走得到——层级 2 的唯一来源就是 is_superuser，
    所以"更高层级 → 404"那条分支今天是防御性的（要动超管只有 reset_password.py）。
    """
    c = as_role("admin")
    with get_conn() as conn:
        sup = conn.execute("SELECT id FROM app_user WHERE is_superuser = 1").fetchone()["id"]
    r = c.patch(f"/api/users/{sup}", json={"display_name": "试图改名"})
    assert r.status_code == 422, r.text
    assert "超级用户" in r.json()["detail"]
    # httpx 的 .delete() 不收 json，删用户要带 body ⇒ 走 request()
    d = c.request("DELETE", f"/api/users/{sup}", json={})
    assert d.status_code == 422, f"删超管也该被同样挡住，实得 {d.status_code}"


def test_管理员不能改自己的角色也不能停用自己(as_role, people):
    c = as_role("admin")
    me = people["admin"]["id"]
    assert c.put(f"/api/users/{me}/roles", json={"roles": ["viewer"]}).status_code == 400 or \
        c.put(f"/api/users/{me}/roles", json={"roles": ["viewer"]}).status_code == 422
    r = c.patch(f"/api/users/{me}", json={"is_active": False})
    assert r.status_code in (400, 409, 422), f"停用自己应被拒，实得 {r.status_code}"


def test_内置_admin_角色的权限点后端也拦(as_role):
    """前端把 admin 列禁了勾；真正的门在服务端（规格 01-4.8.1-5）。"""
    c = as_role("superadmin")
    with get_conn() as conn:
        rid = conn.execute("SELECT id FROM role WHERE code='admin'").fetchone()["id"]
        # bootstrap 建的超管带着"必须改初始口令"标记，会被 deps 那道闸门挡在 403；
        # 这条测的是权限点不是改密闸门，先把标记清掉（改密闸门另有测试）
        uid = as_role.id("superadmin")
        old = conn.execute("SELECT must_change_password FROM app_user WHERE id=?", (uid,)).fetchone()[0]
        conn.execute("UPDATE app_user SET must_change_password = 0 WHERE id=?", (uid,))
    try:
        r = c.put(f"/api/roles/{rid}/permissions", json={"permissions": []})
        assert r.status_code == 422, r.text
        assert "admin" in r.json()["detail"]
    finally:
        with get_conn() as conn:
            conn.execute("UPDATE app_user SET must_change_password = ? WHERE id=?", (old, uid))


def test_打开项目不推进_updated_at(as_role, seeded):
    """规格 01-4.1-B3：打开不是修改。混了以后"最后修改"就不再表示内容动过。"""
    c = as_role("editor")
    with get_conn() as conn:
        before = conn.execute("SELECT updated_at, last_opened_at FROM project WHERE id=?",
                              (seeded["project_id"],)).fetchone()
    r = c.post(f"/api/projects/{seeded['project_id']}/open")
    assert r.status_code == 204
    with get_conn() as conn:
        after = conn.execute("SELECT updated_at, last_opened_at FROM project WHERE id=?",
                             (seeded["project_id"],)).fetchone()
    assert after["updated_at"] == before["updated_at"], "updated_at 被打开动作推进了"
    assert after["last_opened_at"] is not None


# ---------------------------------------------------------------- 上传安全
def _png() -> bytes:
    return bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                         "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")


def test_上传校验四件事(as_role, seeded, fresh_project):
    """类型白名单 / 文件头对不上 / 超大 / 正常成功，四条都要有明确回码。"""
    from config import FILES_DIR
    pid = fresh_project("editor")
    c = as_role("editor")
    aid = c.post(f"/api/projects/{pid}/assets",
                 json={"kind": "character", "name": f"上传测试_{uuid.uuid4().hex[:6]}"}).json()["id"]

    fake = c.post(f"/api/assets/{aid}/images",
                  files={"file": ("fake.png", b"#!/bin/sh\necho not an image", "image/png")})
    assert fake.status_code == 415, f"文件头与类型不符应 415，实得 {fake.status_code}"

    heic = c.post(f"/api/assets/{aid}/images",
                  files={"file": ("x.png", b"\x00\x00\x00\x18ftypheic", "image/png")})
    assert heic.status_code == 415 and "HEIC" in heic.json()["detail"]

    gif = c.post(f"/api/assets/{aid}/images",
                 files={"file": ("x.gif", b"GIF89a" + b"\x00" * 20, "image/gif")})
    assert gif.status_code == 415, "白名单外类型必须拒"

    big = c.post(f"/api/assets/{aid}/images",
                 files={"file": ("big.png", _png() + b"\x00" * (21 * 1024 * 1024), "image/png")})
    assert big.status_code == 413, f"超过 20MB 应 413，实得 {big.status_code}"

    ok = c.post(f"/api/assets/{aid}/images", files={"file": ("ok.png", _png(), "image/png")})
    assert ok.status_code == 200, ok.text
    rel = ok.json()["ref_images"][0]
    assert (FILES_DIR / rel).is_file(), "登记了却没落盘"
    assert rel.startswith(f"{aid}/"), f"路径应落在资产目录下：{rel}"


def test_删除图片不能越出上传目录(as_role, seeded, fresh_project):
    """path 是客户端给的：拼出来的路径必须仍在 FILES_DIR 内，且不登记的直接拒。"""
    pid = fresh_project("editor")
    c = as_role("editor")
    aid = c.post(f"/api/projects/{pid}/assets",
                 json={"kind": "scene", "name": f"穿越_{uuid.uuid4().hex[:6]}"}).json()["id"]
    r = c.delete(f"/api/assets/{aid}/images", params={"path": "../../etc/passwd"})
    assert r.status_code == 404, f"未登记的路径应 404，实得 {r.status_code}"
    assert Path("/etc/passwd").is_file(), "系统文件当然还在"


# ---------------------------------------------------------------- 前端出口
def test_三个删除接口不再假成功():
    """W00 抓到的真 bug：这三个 DELETE 漏了 toJson，后端拒绝也照样刷新成「已删除」。

    2026-11-08 起 api.js 的请求收成 get/send 两个出口，两个出口内部都调 toJson，
    所以「这一行有没有 fetch + toJson」不再是有效判据——改成钉真正的不变式：
    这三个方法必须走统一出口（get/send），**不许裸 fetch**。裸 fetch 正是当年
    那个 bug 的来源（漏写 .then(toJson)，403 也当成功）。
    """
    src = (FRONTEND / "js" / "api.js").read_text()
    for fn in ("deleteEpisode", "deleteShot", "deleteAsset"):
        line = next((l for l in src.split("\n") if fn in l), "")
        assert line.strip(), f"{fn} 不见了"
        assert "send(" in line or "get(" in line, (
            f"{fn} 没有走统一出口（get/send）：{line.strip()}")
        assert "fetch(" not in line, (
            f"{fn} 用了裸 fetch——当年就是这个写法漏了 toJson：{line.strip()}")


def test_统一出口之外不许直接调_toJson():
    """HTTP 响应由 request 统一解析，读取总数的端点同样走这个出口。"""
    src = (FRONTEND / "js" / "api.js").read_text()
    before, request_and_callers = src.split("async function request(", 1)
    request, callers = request_and_callers.split("\nconst send =", 1)

    def uses_to_json(source):
        return [line.strip() for line in source.splitlines()
                if "toJson" in line and not line.strip().startswith(("//", "*"))]

    assert uses_to_json(before) == ["async function toJson(res) {"]
    assert uses_to_json(request) == ["const payload = await toJson(res);"]
    assert not uses_to_json(callers)


def test_业务视图不直接拼_url():
    """规格 01-6-6／02 §3.1：前端只用 api.js 一个出口，视图里不该出现 fetch(。"""
    offenders = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        if "fetch(" in f.read_text():
            offenders.append(f.name)
    assert not offenders, f"这些视图绕过了 api.js：{offenders}"


def test_前端一个阻塞式原生弹窗都不许有():
    """`alert`／`confirm`／`prompt` 全站为零。

    历史：这条原来叫 `test_alert_只有_util_一处`，断言是
    `set(hits) == {"util.js"}`——当时 `util.run()` 里留着全站唯一那条 `alert`，
    它作为"统一错误出口"被容忍。2026-11-09 把那条也换了：
    `run()` 是**调用最频繁**的错误出口（"写回失败""删除失败"都走它），
    于是每一次失败都弹一次原生框。原生弹窗有三个具体坏处，不是审美问题：
    它**阻塞**脚本（真浏览器验收里唯一能把脚本挂住的调用）、抢走焦点
    （键盘用户要先去点一下才算处理完）、样式与两套主题脱节。

    现在两条路各有归宿：危险操作确认走 `util.confirmDanger()`，
    一句话反馈派 `app:toast` 事件（`app.js:641` 接住渲染成右下角那条）。
    所以判据从"只许一处"收紧成"一处都不许"，并且**反向验**：
    `util.run()` 真的把失败说出去了，而不是删掉 alert 就什么都不说。
    """
    hits = []
    for f in (FRONTEND / "js").rglob("*.js"):
        for n, line in enumerate(f.read_text().split("\n"), 1):
            code = line.split("//", 1)[0]
            if code.lstrip().startswith("*"):
                continue
            if re.search(r"(?<![\w.$])(alert|confirm|prompt)\s*\(", code):
                hits.append(f"{f.name}:{n}")
    assert not hits, f"前端还留着阻塞式原生弹窗（走 confirmDanger() 或 app:toast）：{hits}"
    # 反向：删掉 alert 必须接上说明，不许静默
    util_src = (FRONTEND / "js" / "util.js").read_text()
    assert "app:toast" in util_src, "util.run() 删掉 alert 后没接上 app:toast"


def test_危险确认不再用原生_confirm():
    """W02-c：删集／删镜／停用账号原来用原生 confirm()，跟两套主题脱节，
    而且"删除"和"知道了"长得一样。现在全站一套 confirmDanger。"""
    hits = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        for n, line in enumerate(f.read_text().split("\n"), 1):
            if re.search(r"(?<![\w.])confirm\s*\(", line) and not line.strip().startswith("//"):
                hits.append(f"{f.name}:{n}")
    assert not hits, f"还在用原生 confirm()：{hits}"


def test_每张表都在横向滚动容器里():
    """W02-d：卡片是 overflow:hidden，窄屏时列被裁掉又没有滚动条。"""
    offenders = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        text = f.read_text()
        tables = text.count("<table")
        wraps = sum("table-wrap" in classes.split() for classes in re.findall(r'class="([^"]*)"', text))
        if tables != wraps:
            offenders.append(f"{f.name}: table={tables} wrap={wraps}")
    assert not offenders, f"表格没包 .table-wrap：{offenders}"


def test_会话过期有统一出口():
    """W02-a：原来只有启动那一次认 401，过期后每个操作只弹一句"失败：未登录"。"""
    assert "app:unauthorized" in (FRONTEND / "js" / "api.js").read_text()
    assert "app:unauthorized" in (FRONTEND / "js" / "app.js").read_text()
    # 登录/改密接口的 401 是"口令错了"，不能拿去挂过期闸门（源码里是转义过的正则）
    assert "login|password" in (FRONTEND / "js" / "api.js").read_text()


def test_有二级页的模块页内也有切换器():
    """W02-d：窄屏侧栏二级标签会收起，页内没有第二个入口就等于把功能藏了。

    只查"已经有真实内容的模块"；生成／音频／审核／设定四页的 subs 目前
    还是装饰，等接真功能时再纳入（那时这条测试要一起改）。

    v0.99 时 system-config.js 只剩一个二级页，所以不在名单里；
    v0.111 它又变成两页（用户管理／角色管理），切换器收回它自己画——
    两个面板只出正文卡片，头部与那一排 chip 只有一个出处。
    模型中心四个工作区是新的多页模块，所以进名单。
    """
    for name in ("assets.js", "writing.js", "models.js", "system-config.js"):
        text = (FRONTEND / "js" / "views" / name).read_text()
        assert "data-kind" in text or "subChipRow" in text, f"{name} 缺页内切换器"
    # 拆页之后：切换器不许在两个面板里各画一遍（一次点击会触发两遍重渲染）
    for name in ("system-users.js", "system-roles.js"):
        text = (FRONTEND / "js" / "views" / name).read_text()
        assert "subChipRow" not in text, f"{name} 自己又画了一排切换器"


def test_页内切换器改完导航必须重渲染():
    """上一条只查"有没有第二个入口"，这条查"这个入口按了有没有反应"。

    2026-11-04 实测：assets.js 的工作区切换器写成 `bindSubChips(root, (i) => {
    setWsIndex(i); })`——只写导航状态、不重渲染，而 ≤860px 时侧栏那一层整块隐藏，
    这一排 chip 是唯一出口，于是"点了没反应、下次刷新莫名跳过去"。全仓八处调用
    只有这一处漏，正是"同一个规矩八处各写一遍"的下场，所以钉成文件级判据。
    """
    views = FRONTEND / "js" / "views"
    # 资产三个工作区共享一个函数，其他页签直接提交导航意图。不能靠相邻监听器里的刷新蒙混过关。
    shared = (views / "asset-workspaces.js").read_text()
    assert re.search(r"function setWsIndex\(sub\)\s*\{\s*gotoEntry\(\{ module: 'assets', sub \}\)", shared)
    bad = []
    for f in views.rglob("*.js"):
        text = f.read_text()
        for m in re.finditer(r"^\s*bindSubChips\(root,\s*([^;]+);", text, re.M):
            if not re.match(r"(?:setWsIndex\)$|sub => gotoEntry\()", m.group(1)):
                bad.append(f"{f.name}:{text[:m.start()].count(chr(10)) + 1}")
    assert not bad, f"这些页内切换器没有通过统一入口导航：{bad}"


def test_业务视图不得提前写跨页目标():
    """编辑被取消时，导航意图不应留给下一页。项目、集由 store 独占写入。"""
    views = FRONTEND / "js" / "views"
    bypass = re.compile(
        r"\bstore\.current(?:Episode)?Id\s*=(?!=)|new CustomEvent\(['\"]app:go"
        r"|\b(?:setParam|setSub|setJobPrefill|setAgentPrefill|setJobListStatus|setReviewReturn|setStudioTarget)\("
    )
    bad = []
    for f in views.rglob("*.js"):
        for line_no, line in enumerate(f.read_text().splitlines(), 1):
            if line.lstrip().startswith(("//", "*", "<!--")):
                continue
            if bypass.search(line):
                bad.append(f"{f.name}:{line_no}")
    assert not bad, f"请把导航交给 gotoEntry 或由 store 处理选择：{bad}"


def test_每个工作区都画得出切换器():
    """窄屏里侧栏二级导航整块隐藏，页内那一排 chip 是**唯一**的跨工作区出口。

    2026-11-04 实测到的：资产中心三个工作区里只有「资产库」自己画了切换器，
    另外两个（资产创作／文本提取）各写各的页头——于是从资产库切进「资产创作」之后，
    380px 上既回不去也换不到第三个工作区，等于把人关在一个页面里。
    判据：三个视图文件里都要同时出现"渲染切换器"与"绑定切换器"两件事。
    """
    views = ("assets.js", "asset-studio.js", "asset-triage.js")
    for name in views:
        text = (FRONTEND / "js" / "views" / name).read_text()
        assert "subChipRow(WS_LABELS" in text, f"{name} 没画工作区切换器"
        assert "bindSubChips(root" in text, f"{name} 画了切换器但没绑——点了没反应"


def test_bindLive_里的绑定都防重复():
    """纪律：凡被 patch 重画出来的控件，绑定住在 `bindLive()`。

    但这条纪律有个反面：**没被重画的那几格是同一批节点**，`bindLive` 每 tick
    跑一遍就会按次数累加监听。2026-11-04 实测漏了两处——跑一条 60 秒的图像作业
    ≈20 个 tick，之后点一次「删这张」连发 20 次 DELETE（后十几次 404 变报错风暴）。
    判据：bindLive 函数体内每个 `querySelectorAll(...).forEach(` 后面 10 行里
    必须出现 `dataset.bound`（同文件里 dropBtn／fillBtn 早就是这么写的）。
    窗口给到 10 行而不是 3 行：这条纪律值得一句解释为什么，
    而把注释压短换不来任何安全性——判据只看"这一处绑定有没有守卫"，不看文体。
    """
    text = (FRONTEND / "js" / "views" / "asset-studio.js").read_text()
    start = text.index("function bindLive(")
    body = text[start:text.index("\nfunction ", start + 10)]
    lines = body.split("\n")
    bad = []
    for i, line in enumerate(lines):
        if re.search(r"querySelectorAll\(.*\)\.forEach\(", line):
            if "dataset.bound" not in "\n".join(lines[i:i + 10]):
                bad.append(line.strip()[:64])
    assert not bad, f"bindLive 里有没防重复的绑定：{bad}"


def test_网格重画后辅助按钮重新绑上():
    """空态与错误态里的「清除筛选」「重试」是 `paintGrid()` 画出来的**新节点**；
    绑在 mount() 里等于首屏有结果时从没绑上（`querySelector` 拿到 null），
    搜一个没命中的词之后点了没反应。2026-11-04 实测，改成 paintGrid 末尾统一绑。
    """
    text = (FRONTEND / "js" / "views" / "assets.js").read_text()
    start = text.index("function paintGrid(")
    body = text[start:text.index("\nfunction ", start + 10)]
    assert "bindGridHelp(root)" in body, "paintGrid 重画之后没有重绑网格里的辅助按钮"
    # 一次性绑定必须已经撤掉：同一颗钮绑两处＝点一次跑两遍
    assert len(re.findall(r"\[data-clear\][^;]*addEventListener", text)) == 1, \
        "[data-clear] 不止绑了一处"
    assert len(re.findall(r"\[data-retry\][^;]*addEventListener", text)) == 1, \
        "[data-retry] 不止绑了一处"


def test_模型中心的二级页与模块清单一致():
    """modules.js 的 subs 与视图里的 SUBS 必须是同一个数组。

    这条不是洁癖：router 会把越界的二级下标钳回 0（router.js:39），
    所以两处不一致的后果是"最后一个页签永远打不开"，
    而且不报错——阶段 E 的整季页签就是这么悄悄哑掉的（产线中心有同类注释）。
    只钉模型中心这一个模块：别的模块各用 WORKSPACES／TABS 等不同名字，
    现在写一个通用解析器会比页面更容易错。
    """
    import re

    modules = (FRONTEND / "js" / "modules.js").read_text()
    # 2026-11-08 拆分后 SUBS 住在 models/shared.js（入口只 import 不声明）。
    view = (FRONTEND / "js" / "views" / "models" / "shared.js").read_text()
    block = re.search(r"id: 'models'.*?subs: \[([^\]]*)\]", modules, re.S)
    assert block, "modules.js 里找不到模型中心的 subs"
    listed = re.findall(r"'([^']+)'", block.group(1))
    declared = re.findall(r"'([^']+)'", re.search(r"const SUBS = \[([^\]]*)\]", view).group(1))
    assert listed == declared, f"侧栏写的是 {listed}，页内切换器是 {declared}"


# ---------------------------------------------------------------- 口径单一来源
def _js_object_literal(src: str, name: str) -> dict[str, str]:
    """从 JS 源码里取出 `const NAME = { ... };` 的键与**值原文**（不执行 JS）。

    机器上没有 node，也不打算为一条测试装一个 JS 解析器：这里只按"一行一个键"
    的字面量形状取，取不到就报错让写测试的人改写法。刻意不做完整解析——
    真解析 JS 的话，这条守卫本身就成了第二个容易出错的前端。
    """
    start = src.find(name)
    assert start >= 0, f"源码里找不到 {name}"
    brace = src.find("{", start)
    assert brace >= 0, f"{name} 后面没有对象字面量"
    depth, end = 0, brace
    for i in range(brace, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    body = src[brace + 1:end]
    # 一行可能写好几对（enums.js 的 CAPS 就是紧凑写法），所以整段扫而不是逐行 split
    body = re.sub(r"(?m)^\s*(//.*|/\*.*?\*/)$", "", body)
    pairs = re.findall(r"([A-Za-z_][\w]*):\s*(\[[^\]]*\]|'[^']*'|\{[^}]*\})", body)
    return {k: v.strip() for k, v in pairs}


def _js_array(src: str, name: str) -> list[str]:
    """取 `export const NAME = ['a', 'b'];` 的字符串元素。"""
    m = re.search(re.escape(name) + r"\s*=\s*\[([^\]]*)\]", src)
    assert m, f"源码里找不到数组 {name}"
    return re.findall(r"'([^']*)'", m.group(1))


def test_前端作业状态表和后端枚举对齐():
    """job.status 的说法与配色只有一份，且必须真的跟着后端。

    这一条是本轮体检的落点：同一张表原来在五个视图文件里各写一遍，
    其中 asset-studio 与 asset-detail 那份**漏了 cancel_requested**——
    "取消中"的作业还在进程里跑，那一页却当它已经结束，于是轮询停掉、按钮放开。
    少一个值不会报错，只会让界面骗人，所以必须机器对。
    """
    import models
    from repositories.ordering import capability_order
    js = (FRONTEND / "js" / "validation.js").read_text()
    table = _js_object_literal(js, "JOB_STATUS =")
    assert list(table) == list(models.JOB_STATUSES), (
        f"前端 {list(table)} ≠ 后端 {list(models.JOB_STATUSES)}")
    # 后端字典里的中文必须和前端兜底文案逐字一致
    for code, raw in table.items():
        inner = raw.strip().lstrip("[").rstrip("]").split(",")
        assert len(inner) == 2, f"JOB_STATUS.{code} 形状不是 [配色, 文案]：{raw}"
        assert inner[1].strip().strip("'") == models.JOB_STATUSES[code], (
            f"{code} 的文案前端「{inner[1]}」／后端「{models.JOB_STATUSES[code]}」")
    # 在飞／终态两个集合：前者＝queued + JOB_RUNNING，后者＝JOB_FINISHED
    assert _js_array(js, "JOB_ACTIVE") == ["queued", *models.JOB_RUNNING]
    assert _js_array(js, "JOB_TERMINAL") == list(models.JOB_FINISHED)
    # 顺序的权威也在这里：能力与运行位置的 CASE 由 models 的键序现推，
    # 库里躺着认不出来的值时它排最后，不冒充"最常用的那一档"
    assert "'text' THEN 1" in capability_order()
    assert capability_order().count("WHEN") == len(models.CAPABILITIES)


def test_前端枚举表和后端枚举对齐():
    """能力／运行位置／计费单位在界面上只有一份中文叫法。

    原来抄出过真事故：`writing.js` 把 character 写成「千字」，
    后端 models.UNITS 是「字符」；`models.js` 把 million_token 写成「百万 token」。
    同一张价格卡在两屏上是两种单位说法，而单位恰恰是给人对账用的。
    """
    import models
    import adapters
    from typing import get_args, get_type_hints
    assert set(get_args(models.BillingUnit)) == set(models.UNITS)
    assert get_type_hints(adapters.Price)["unit"] == models.JobEstimateIn.model_fields["unit"].annotation
    js = (FRONTEND / "js" / "enums.js").read_text()
    for name, source in (("CAPS =", models.CAPABILITIES),
                         ("MODES =", models.BACKENDS),
                         ("UNITS =", models.UNITS),
                         ("REG_SOURCES =", models.REG_SOURCES)):
        table = _js_object_literal(js, name)
        assert table == {k: f"'{v}'" for k, v in source.items()}, (
            f"{name} 与后端不一致：前端 {table}／后端 {source}")

    # 上面那半只钉得住 enums.js **自己**跟后端一致，看不见"某个视图又抄了一份"。
    # 后半截扫视图，因为 `models.js` 的价格牌正是这么抄出事的：本地那张表只抄了
    # 三档，于是 `token`／`request`／`minute`／`character` 四档把英文 code 直接念在
    # 界面上（「8 元/token」），抄下来的 `million_token` 还写成「百万 token」。
    # 锚只认 `million_token`／`second` 这两个不会撞车的键名——`character` 在资产那边
    # 是"人物／角色"的意思，拿它当锚会误报两条正常代码。
    copies = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"\b(million_token|second):\s*'[^']*[一-鿿]", line):
                copies.append(f"{f.name}:{n}: {line.strip()[:70]}")
    assert not copies, (
        "这些行在视图里又抄了一份计费单位表，改成 import enums.js 的 unitLabel："
        + "；".join(copies))


def test_视图不再自己写第二份状态字典():
    """`views/*.js` 里不许再出现 job 状态字面量的第二份表。

    上一轮是"复制一份字典"，这一轮起是"import 那一份"。守的是复制这个动作，
    所以扫描整个目录而不是点某几个文件——新页面也会犯同样的错。
    """
    offenders = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.match(r"\s*(queued|starting|needs_attention|cancel_requested):"                          r"\s*(\[|'|\{)", line):
                offenders.append(f"{f.name}:{n}")
    assert not offenders, f"这些行又在视图里抄了一份作业状态表：{offenders}"


def test_前端调用的api方法名必须真的存在():
    """`api.X()` 的 X 必须在 `api.js` 的导出对象里，一个都不许凭印象写。

    直接起因（2026-11-09 体检）：`generate.js:1857` 调 `api.modelScenes()`，而
    801b2c9 把 api.js 收敛成 get/send 出口时压根没导出过这个名字——git log -S
    确认它从未存在。这不是"接口 404"那种能看见的坏：`Promise.all([..., api.modelScenes()...])`
    里方法名写错是**同步抛 TypeError**，挂在返回 value 上的 `.catch()` 根本来不及
    接管，外层 try 把它咽进一个永不渲染的 `optionsError`，于是提交弹窗的场景／
    路线／槽位三个下拉一起变空而页面一声不吭。`generate_scene_check.py` 当场 8 项红。

    机器上没有 node、也不给一条测试装 JS 解析器：按"两空格缩进一行一键"的字面量
    形状取导出名（api.js 全文就是这个写法），调用面扫 views/（含 models/ 子目录）
    与 app.js。动态取用 `api[name]` 不在射程内——那是注释里要写明的豁免，不是漏网。
    """
    src = (FRONTEND / "js" / "api.js").read_text()
    start = src.find("export const api = {")
    assert start >= 0, "api.js 的导出形状变了，这条守卫要跟着改而不是静默放行"
    depth, end = 0, start
    for i in range(start + len("export const api = "), len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    exports = set(re.findall(r"(?m)^  ([A-Za-z_]\w*):", src[start:end]))
    assert len(exports) > 100, f"导出名只取到 {len(exports)} 个，多半是形状解析漂了"

    offenders = []
    files = (list((FRONTEND / "js" / "views").glob("*.js"))
             + list((FRONTEND / "js" / "views").rglob("*.js"))
             + [FRONTEND / "js" / "app.js"])
    for f in dict.fromkeys(files):          # 去重：glob 与 rglob 在 views 顶层重叠
        for n, line in enumerate(f.read_text().splitlines(), 1):
            for name in re.findall(r"\bapi\.([A-Za-z_]\w*)\s*\(", line):
                if name not in exports:
                    offenders.append(f"{f.name}:{n}: api.{name}()")
    assert not offenders, (
        "这些调用点用了 api.js 没导出的方法名（同步 TypeError，.catch 接不住）："
        + "；".join(offenders))


def test_多久前只有util一处写法():
    """「多久前」只许住 `js/util.js` 的 `agoText()`。

    起因是使用侧指着运行监控那张 worker 表说「46045s 前不好算」。查下去病根不是单位，
    是**同一件事有两份定义**：`views/models.js` 直接拼 `${age_seconds}s 前`，
    `views/pipeline.js` 自己有个只到小时的 agoText——同一份 `/api/worker/status`
    在两个页面念出两种精度。心跳新旧是判断"要不要重启 worker"的依据，不该让人做除法。

    守的是"再写一份"这个动作，所以扫整个 views 目录而不是点那两个文件。
    """
    offenders = []
    # 2026-11-08 起 views/ 下还有一层子目录（models/repo.js 等），要一并扫到，
    # 否则「再写一份 agoText」可以躲进子目录不被发现。
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + list((FRONTEND / "js" / "views").rglob("models/*.js")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"function agoText", line):
                offenders.append(f"{f.name}:{n} 又定义了一份 agoText")
            elif re.search(r"\}s 前", line) or re.search(r"seconds\s*/\s*(60|3600)", line):
                offenders.append(f"{f.name}:{n} 又手写了一遍相对时间")
    assert not offenders, f"这些行在视图里另写了一份「多久前」：{offenders}"

    # 反向半边：两张 worker 表必须真在调用那一处，不然扫描通过而行为没改。
    # 2026-11-08 拆分后模型中心的运行监控搬到 models/monitor.js。
    for rel in ("views/models/monitor.js", "views/pipeline.js"):
        text = (FRONTEND / "js" / rel).read_text()
        assert "agoText(" in text, f"{rel} 的 worker 表没用 util.js 那一份 agoText"
    util = (FRONTEND / "js" / "util.js").read_text()
    assert "86400" in util, "util.js 的 agoText 没有天这一级，2 天前的行还会念成 66 小时"


def test_金额格式化只有util一处写法():
    """金额只许用 `js/util.js` 的 `formatMoney()` 格式化。

    与上一条同形：`views/pipeline.js` 原先自带一份
    `money()` —— `toFixed(2)` 加 `currencies[0] || 'CNY'`。三个后果：

    * 金额为 `null` 时显示 `¥0.00`——**凭空造一个数**，本该是「—」；
    * 小额被吃掉：云端按秒计价，¥0.0036 显示成 `¥0.00`；
    * 没有币种时硬套 `¥`。整季全是本地作业时后端 `currencies` 是空数组
      （`repositories/seasons.py:216` 的 `DISTINCT ... IS NOT NULL` 查不到行），
      于是"没有可计价的花费"被显示成"花了 0 元"——会被当成对账结论。

    守两件事：别的 `views/` 文件不许再写一份金额格式化；`util.js` 那一份
    必须真的被 `pipeline.js` 用上（不然扫描通过而行为没改）。
    """
    offenders = []
    for f in list((FRONTEND / "js" / "views").glob("*.js")) + \
            list((FRONTEND / "js" / "views").rglob("models/*.js")):
        src = f.read_text()
        lines = src.splitlines()
        for n, line in enumerate(lines, 1):
            m = re.search(r"function (money|formatMoney|fmtMoney)\s*\(", line)
            if m:
                # **转发包装不算第二份口径**：`asset-studio.js` 的 `fmtMoney`
                # 整个函数体就是 `return formatMoney(...)`；`pipeline.js` 的
                # `money()` 也只是"从数组里取币种、无币种念「—」"再转交。
                # 判据取**整个函数体**（花括号配平到底），不是函数名也不是行数——
                # 按行数取窗口会被注释长短影响，那是假判据。
                depth, body_lines = 0, []
                for ln in lines[n - 1:]:
                    body_lines.append(ln)
                    depth += ln.count("{") - ln.count("}")
                    if depth <= 0 and len(body_lines) > 1:
                        break
                body = "\n".join(body_lines)
                if re.search(r"return\s+formatMoney\s*\(", body):
                    continue
                offenders.append(f"{f.name}:{n} 又定义了一份金额格式化")
            # 绕过 formatMoney 自己除 1e6 再定小数位，同样是第二份口径
            elif re.search(r"/\s*1_?000_?000", line) and "toFixed" in line:
                offenders.append(f"{f.name}:{n} 自己把 micros 换算成金额")
    assert not offenders, "金额格式化只该有 util.js 那一份：" + "；".join(offenders)

    pipeline = (FRONTEND / "js" / "views" / "pipeline.js").read_text()
    assert "formatMoney(" in pipeline, \
        "pipeline.js 的整季成本没有走 util.js 的 formatMoney()"
    # 无币种必须念「—」而不是造一个 0：本地作业不按量计费。
    util = (FRONTEND / "js" / "util.js").read_text()
    assert "return '—'" in util, "formatMoney 丢了 micros 为 null 时的「—」"


def test_队列行数超过一页时说出真实总数():
    """队列总数来自同筛选请求的响应头，成本汇总只按项目统计。"""
    src = (FRONTEND / "js/views/generate.js").read_text()
    api = (FRONTEND / "js/api.js").read_text()
    jobs = api.split("jobs: async (params", 1)[1].split("\n  job:", 1)[0]
    request = api.split("async function request(", 1)[1].split("\nconst send =", 1)[0]
    assert "{ withTotal: true }" in jobs
    assert "res.headers.get('X-Total-Count')" in request
    scope = (FRONTEND / "js/job-queue-scope.js").read_text()
    assert "const query = queueQuery(state, showSupersededJobs)" in src and "api.jobs(query, options)" in src
    assert "q: state.q, limit: state.pageSize" in scope and "offset: Math.max(" in scope
    assert "orphan_only: orphan || undefined" in scope and "project_id: orphan ? undefined" in scope
    assert "query.orphan_only ? null : api.jobCosts(" in src
    assert "const page = jobsResult.value" in src and "Number(page.total" in src
    assert "state.total = total || state.jobs.length" in src
    # 当前页的三类状态只处理该页。匹配总数独立读取响应头。
    stats = src.split("function statsHtml()", 1)[1].split("当前匹配", 1)[0]
    assert "data-page-costs" in stats and "countText(pageCounts(state.jobs))" in stats
    matching = stats.rsplit('<span class="gen-stat"', 1)[-1]
    assert "state.error ? '—' : state.total" in matching and "total_jobs" not in stats
    assert "state.jobs" not in matching


def test_样式表花括号配平():
    """app.css 必须括号配平，且不能出现"没有选择器的规则体"。

    为什么写成一条测试：删死规则时按行数删，连着两次把隔壁的规则啃掉半截——
    一次吃了还在用的 `.t-dim{}`，一次吃了 `.modal{` 的头两行，
    还有一处更早的删除留下了没有选择器的声明体。CSS 坏规则浏览器不报错，
    它只是整条丢掉，于是界面"有点不对"但没人能指出哪里不对，也没有任何测试会红。
    """
    text = (FRONTEND / "css" / "app.css").read_text()
    depth = 0
    for n, line in enumerate(text.splitlines(), 1):
        depth += line.count("{") - line.count("}")
        assert depth >= 0, f"app.css:{n} 多出来一个 }}（上一轮删规则删坏了）"
    assert depth == 0, f"app.css 结尾还差 {depth} 个 }}"
    # 没有选择器的规则体：注释块刚结束就出现"缩进的声明行"
    lines = text.splitlines()
    depth = 0
    for n, line in enumerate(lines, 1):
        # 注释写在规则**体外**（depth 为 0）之后紧接一条声明，就是上一轮那种
        # "选择器被删了、声明体留着"的坏规则；写在规则体内是正常的解释，不报。
        if depth == 0 and n > 1 and lines[n - 2].strip().endswith("*/") \
                and re.match(r"\s+[\w-]+\s*:", line):
            raise AssertionError(f"app.css:{n} 是一条没有选择器的规则体：{line.strip()}")
        depth += line.count("{") - line.count("}")
        depth = max(depth, 0)


def test_建单路径只有这一份清单(backend_sources):
    """限制 `job_repo.create` 与 `job_repo.record_import` 直调点。新增入口必须说明如何校验和防止重复建单。

    通用建单走 submit_job。文档 AI 与抽取各自验价，共用写事务内查重和建单。
    合成建单有自己的幂等键与事务。导入成品只登记本地原件，按业务归属、请求键和摘要校验。
    """
    # 用 AST 数真调用，不按文本数：asset_studio.py 的模块注释里写着
    # "`job_repo.create()` 建过作业"，文本计数会把一句解释当成一条旁路。
    hits: dict[str, int] = {}
    for f in backend_sources:
        n = 0
        for node in ast.walk(ast.parse(f.read_text())):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in ("create", "record_import"):
                base = func.value
                if isinstance(base, ast.Name) and base.id == "job_repo":
                    n += 1
        if n:
            hits[str(f.relative_to(BACKEND))] = n
    assert hits == {
        "services/jobs_pkg/admission.py": 1,
        "services/jobs_pkg/local_results.py": 1,
        "services/_text_jobs.py": 1,
        "composition/service.py": 1,
    }, (f"建单点与本表不符，新增旁路前先想清楚它过不过三条闸门：{hits}")


def test_告警标签和后端告警码对齐():
    """队列告警的中文名只有一份，且必须覆盖后端真会发出的那些 code。

    原来这一张表在两个视图里各有一份（生成中心叫 ALERT_CODE、首页叫 ALERT_LABEL），
    模型中心的运行监控干脆没写——同一句告警在生成中心是「待核对」、
    在模型中心是 `needs_attention`。英文 code 只该用于样式分档。
    """
    import re as _re

    js = (FRONTEND / "js" / "validation.js").read_text()
    table = _js_object_literal(js, "ALERT_LABEL =")
    # 后端唯一出处：`queue_health()` 里 `alerts.append({"code": ...})` 那几行。
    # 2026-11-08 `services.py` 拆成 `services/` 包后它们在 `services/jobs.py`；
    # 这里**扫整个包**而不是点某个文件——以后再挪位置，这条测试不该跟着改。
    backend = set()
    for src_file in sorted((BACKEND / "services").rglob("*.py")):
        backend |= set(_re.findall(
            r'\{"level": "(?:bad|warn)", "code": "([a-z_]+)"',
            src_file.read_text(encoding="utf-8")))
    assert backend, "没在后端找到告警码，说明这条测试的取样方式过期了"
    assert set(table) == backend, f"前端 {sorted(table)} ≠ 后端 {sorted(backend)}"
    # 首页、生成中心与运行监控共用带动作的告警，统一走 validation 的译名。
    for rel in ("views/generate.js", "views/overview.js", "views/models/monitor.js", "job-alerts.js"):
        src = (FRONTEND / "js" / rel).read_text()
        if rel != "job-alerts.js":
            assert "workerAlerts(" in src and "job-alerts.js" in src, f"{rel} 没走共用告警组件"
        else:
            assert "alertLabel(" in src and "validation.js" in src, f"{rel} 没走唯一出口"
        assert "const ALERT_CODE" not in src and "const ALERT_LABEL" not in src, \
            f"{rel} 又抄了一份告警标签"


def test_同视图重绘不重播入场动画():
    """切项目、保存、轮询都会走同一条重绘路径，它不许重播 `view-in`。

    病根：`router.js` 用 `root.classList.toggle("cold", firstPaint)` 决定要不要压掉
    入场动画，而 `firstPaint` 首屏之后恒为 false——于是每一次同视图刷新都重播一遍
    `view-in`（整块从透明+裁切变成不透明），而切项目一次连发两三条 refresh，
    肉眼就是连续闪屏。

    这条读源码而不是走浏览器：动画只在真浏览器里看得见，但"判据有没有带上
    sameView"在源码层面就能钉死，且比开一次 CDP 快三个数量级。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "router.js").read_text()
    code = "\n".join(line for line in js.split("\n")
                      if not line.strip().startswith(("//", "*", "/*")))
    # 入场动画的判据必须同时看首屏与同视图刷新
    assert "firstPaint || sameView" in code, (
        "cold 的判据又只判首屏了：同视图重绘会重播入场动画（切项目闪屏）")
    # sameView 必须算在「那一处」cold 之前——顺序反了它当时还是 undefined。
    # 锚点要认准带判据的那一次 toggle：文件里另有几处 `toggle('cold', false)`
    # 是错误兜底卡片用来把动画压掉的，它们本来就在前面（2026-11-11 加了按需
    # 加载的模块取不下来分支之后，按 `classList.toggle('cold'` 找第一次出现
    # 会抓到那一处，于是这条守卫对着错误的位置比大小，误报）。
    i_same = code.index("const sameView =")
    i_cold = code.index("classList.toggle('cold', firstPaint || sameView)")
    assert i_same < i_cold, "sameView 算在 cold 之后了，判据拿到的是旧值"


def test_切项目不连发三次整页重绘():
    """切一次项目不许派三条 refresh 各重绘一遍。

    原来 `store.select()` 派三次 `app:refresh`（立刻一次、loadEpisodes 回来一次、
    openProject + load 回来一次），每次都是整页 `innerHTML` 重写。
    即使动画已压掉，三次整页重写本身也会让列表闪、焦点丢。
    写回成功后立刻通知换项目，集清单和最近打开合并为一次后续页面刷新。
    写回失败的单独分支由导航浏览器回归校验。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "store.js").read_text()
    seg = js.split("  async commitProject(", 1)[1].split("\n  },", 1)[0]
    assert seg.index("await writeContext(id, episode)") < seg.index("this.resetProject(id)")
    success = seg.split("this.resetProject(id)", 1)[1]
    assert success.index("app:refresh") < success.index("this.loadEpisodes(")
    assert success.count("app:refresh") <= 2, "切项目的成功路径最多发两次整页刷新"
    assert "Promise.allSettled([episodes, recent])" in success


def test_自绘下拉照抄原生控件的宽高():
    """夜间主题把 `<select>` 换成自绘按钮，两者的宽高必须一致。

    病根：外壳 `.fv-pick` 是 `width:100%` 按内容撑开，原生 `<select>` 多半带固定
    宽度（项目中心排序下拉 `.proj-sort{width:112px}`，实测 318→296）；高度上原生
    靠浏览器默认行高约 31px，自绘按钮 `padding:8px 10px` 约 38px。
    于是替换那一刻卡片头 56→63、整块跟着挪 —— 切项目时「列表先一个大小、
    后又变一个大小」就是这两处叠加。

    这条读源码：浏览器里量得出来，但"有没有抄宽度/高度"在源码层面就能钉死。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "pick.js").read_text()
    code = "\n".join(line for line in js.split("\n")
                      if not line.strip().startswith(("//", "*", "/*")))
    assert "wrap.style.width = cs.width" in code, "外壳没抄原生宽度"
    assert ("wrap.style.height = cs.height" in code or "wrap.style.height = selHeight" in code), "外壳没抄原生高度"
    assert "btn.style.height = selHeight" in code, "按钮没跟外壳同高"


def test_重绘当场就补自绘下拉():
    """`router.renderView` 必须在同一次渲染里调 `applyPicks`，不能只靠 80ms 去抖。

    `app.js` 的 MutationObserver 有 80ms 去抖；只靠它的话，每次重绘都会先
    摆出原生控件、80ms 后才换成自绘的。同帧补一次，中间态就没有了。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "router.js").read_text()
    code = "\n".join(line for line in js.split("\n")
                      if not line.strip().startswith(("//", "*", "/*")))
    assert "applyPicks(root)" in code, "路由没在渲染里补 applyPicks"
    assert "view.mount?.(root, owner.signal)" in code
    code = code.split("async function renderTarget(", 1)[1]
    i_mount = code.index("mountView(view, root, id)")
    i_pick = code.index("applyPicks(root)")
    assert i_mount < i_pick, "applyPicks 要在 mount 之后（视图可能刚插了 select）"

def test_顶栏不再重复显示_worker_状态():
    """顶栏只保留一份可进入监控的真实心跳，不在侧栏重复展示。"""
    html = (FRONTEND / "index.html").read_text()
    js = (FRONTEND / "js" / "app.js").read_text()
    assert "worker-pill" not in html and "worker-pill" not in js
    assert html.count('id="worker-label"') == html.count('id="worker-dot"') == 1
    assert 'id="worker-status"' in html and 'id="worker-label"' in html.split('<header class="topbar">')[1]
    assert 'id="worker-label"' not in html.split('<main>')[0]


def test_顶栏队列计数与进程在线状态独立():
    """排队和运行总数只标在队列上，读取失败不得显示空闲。"""
    html = (FRONTEND / "index.html").read_text()
    js = (FRONTEND / "js" / "app.js").read_text()
    assert html.count('id="queue-toggle"') == html.count('id="queue-label"') == 1
    assert 'aria-controls="right-dock"' in html
    assert "trigger.dataset.busy = String(total > 0)" in js
    assert "counted ? q.queued + q.running : null" in js


def test_侧栏底部不再挂快速跳转提示():
    """`⌘K 快速跳转` 那行小字收掉了，但功能必须还在。

    撤的是提示，不是入口：按 ⌘K / Ctrl+K 仍能唤起命令面板。
    这条同时钉两件事，免得下次有人「顺着搜索结果」把快捷键一起删了。
    """
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text()
    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "app.js").read_text()
    # 只查可见行：HTML 注释里说明「这行为什么撤」是必要的，不该被判成提示还在。
    # 顶栏可以有独立的命令面板按钮。只验证主侧栏。
    sidebar = re.search(r'<aside\b[^>]*\bid="sidebar"[^>]*>(.*?)</aside>', html, re.S)
    assert sidebar is not None, "找不到主侧栏"
    visible = re.sub(r"<!--.*?-->", "", sidebar.group(1), flags=re.S)
    assert "快速跳转" not in visible, "侧栏底部又挂上快速跳转提示了"
    assert "'k'" in js and "pal.hidden ? open() : close()" in js, (
        "⌘K 快捷键没了：撤的该是提示，不是功能")

def test_模型仓库筛选下拉有不折行的宽度():
    """能力、来源和状态三个下拉都要保留宽度约束，且自绘按钮不许折行。

    病根：原生 `<select>` 没给宽度时按**最短选项**算宽（实测四字只给 92px），
    夜间主题换成自绘按钮后 pick.js 把这个宽度照抄过去，文字就折成两行。
    给 .repo-filter 一个够放一行文字＋箭头的宽度，并压住 nowrap。
    """
    from pathlib import Path

    # 2026-11-08 拆分后模型仓库的标记住在 models/repo.js
    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "views" / "models" / "repo.js").read_text()
    css = (Path(__file__).resolve().parents[2] / "frontend" / "css" / "app.css").read_text()
    filters = ("repo-cap", "repo-source", "repo-state")
    assert js.count('class="ctl repo-filter"') == len(filters)
    for field in filters:
        assert js.count(f'<select class="ctl repo-filter" id="{field}"') == 1, field
    assert ".repo-filter{width:" in css, "没给显式宽度（原生按最短选项算 92px 会折行）"
    assert "white-space:nowrap" in css, "自绘按钮没压住折行"

def test_下拉浮层宽度与按钮等宽锁定且长选项单行截断带悬停全称():
    """下拉浮层宽度必须严格与触发按钮等宽锁定，禁止向外扩宽破坏列宽；
    每个选项必须携带 title 属性，CSS 必须单行截断（text-overflow:ellipsis），
    鼠标悬停时展示完整全称，杜绝折行撕裂。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "pick.js").read_text()
    css = (Path(__file__).resolve().parents[2] / "frontend" / "css" / "app.css").read_text()
    code = "\n".join(line for line in js.split("\n")
                      if not line.strip().startswith(("//", "*", "/*")))
    assert "Math.max(Math.round(r.width), 160)" not in code, "浮层宽度又写死 160 了"
    assert "list.style.minWidth = list.style.width" in code or "list.style.width = " in code
    assert "title=" in code, "选项缺少 title 属性（超长截断时鼠标悬停无法查看全称）"
    assert ".fv-pick-opt" in css and "text-overflow:ellipsis" in css, "选项没有加单行截断"
    assert "overflow-wrap:anywhere" not in css.split(".fv-pick-opt")[1].split("}")[0], "选项又被设置了任意处折行"

def test_能力轨下拉占位符不可选中且已选时删除():
    """能力轨的引擎与模型下拉占位符（选择引擎/选择模型）绝不可被选中：
    未选时带 disabled hidden 仅作 placeholder；已选时彻底不生成该 option。
    """
    from pathlib import Path

    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "views" / "models" / "engines.js").read_text()
    pick_js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "pick.js").read_text()
    assert '<option value="">— 选择引擎 —</option>' not in js, "引擎下拉仍存在可点击的裸占位符"
    assert '<option value="">— 选择模型 —</option>' not in js, "模型下拉仍存在可点击的裸占位符"
    assert 'disabled selected hidden' in js, "占位符未设置 disabled 与 hidden 属性"
    assert '!o.hidden' in pick_js, "pick.js 渲染未过滤 hidden 项"

def test_模型中心核心表格统一共享左侧微光聚焦指示条与薄雾():
    """模型中心核心数据表格（能力轨、适配器表、引擎实例表、调用策略、模型仓库）
    必须统一共享家族式悬停聚焦流线（Active Row Accent Bar）与微光薄雾规范。
    """
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "frontend" / "css" / "app.css").read_text()
    assert ".mc-slot-table tr.slot:hover td:first-child::before" in css, "能力轨主行未配置悬停指示条"
    assert ".mc-adapter-table tbody tr:hover td:first-child::before" in css, "引擎表未配置悬停指示条"
    assert ".mc-engine-inst-table tbody tr:hover td:first-child::before" in css, "实例表未配置悬停指示条"
    assert ".policy:hover td:first-child::before" in css, "调用策略表未配置悬停指示条"
    assert "#repo-rows tr:hover td:first-child::before" in css, "模型仓库未配置悬停指示条"

def test_帮助提示浮层不撑爆窄屏横向布局():
    """帮助提示气泡（.tip-pop 与 [data-tip]::before）未悬停时必须脱离布局流（display:none），
    窄屏（max-width:640px）下贴底视口停靠（position:fixed），避免把 380px 页面撑出横向溢出。
    """
    from pathlib import Path

    css = (Path(__file__).resolve().parents[2] / "frontend" / "css" / "app.css").read_text(encoding="utf-8")
    pop_rule = css.split(".help-tip .tip-pop{", 1)[1].split("}", 1)[0]
    pop_hover = css.split(".help-tip.is-open .tip-pop{", 1)[1].split("}", 1)[0]
    attr_rule = css.split(".help-tip[data-tip]:not(:has(.tip-pop))::before{", 1)[1].split("}", 1)[0]
    attr_hover = css.split(".help-tip[data-tip]:not(:has(.tip-pop)):hover::before{", 1)[1].split("}", 1)[0]
    assert "display:none" in pop_rule, ".help-tip .tip-pop 未悬停时未设为 display:none"
    assert "display:block" in pop_hover, ".help-tip.is-open .tip-pop 展开时未恢复 display:block"
    assert "display:none" in attr_rule, "[data-tip]::before 未悬停时未设为 display:none"
    assert "display:block" in attr_hover, "[data-tip]:hover::before 悬停时未恢复 display:block"

    narrow = css.split("@media (max-width:640px){", 1)[1]
    assert ".help-tip .tip-pop" in narrow and "position:fixed" in narrow, "窄屏未将 .tip-pop 转为视口安全停靠"


def test_移动端与平板窄屏排版及Safari防放大适配():
    """保障 iPhone/iPad 窄屏下的基础可用性：
    1. 创作中心两处双栏容器挂了 .as-split，<=820px 自动收成单列，不挤爆右侧编辑器与分镜卡；
    2. 模型中心新增实例四列面板 .mc-add-inst-grid 配齐 <=860px（2 列）与 <=640px（1 列）断点；
    3. <=640px 下表单输入控件抬升至 16px，避免 iOS Safari 聚焦自动放大页面。
    """
    from pathlib import Path

    fe = Path(__file__).resolve().parents[2] / "frontend"
    css = (fe / "css" / "app.css").read_text(encoding="utf-8")
    for panel, module in (("doc-split", "writing-documents.js"), ("shots-split", "writing-shots.js")):
        writing_js = (fe / "js" / "views" / module).read_text(encoding="utf-8")
        tag = re.search(fr'<div [^>]*id="{panel}"[^>]*>', writing_js)
        assert tag and re.search(r'class="[^"]*\bas-split\b', tag.group()), f"{panel} 未挂 .as-split 响应类"
    assert ".as-split{grid-template-columns:minmax(0,1fr)!important}" in css, "缺少 <=820px 的 .as-split 单列规则"
    assert "@media (max-width:860px){.mc-add-inst-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}" in css
    assert "@media (max-width:640px){.mc-add-inst-grid{grid-template-columns:minmax(0,1fr)}}" in css
    narrow_640 = css.split("@media (max-width:640px){", 1)[1].split("/* ---------- W12", 1)[0]
    assert "font-size:16px" in narrow_640, "<=640px 缺少 16px 输入控件防 iOS Safari 自动放大规则"

def test_带布局属性的排版类不许直接用在单元格上():
    """把「哪些类能挂 <td> 上」判成一条可执行的规则，而不是只认识 .t-desc。

    病根（2026-11-07 实测）：.t-desc{display:block;max-width:320px} 本来是给
    单元格**里面**那段次要文字用的，却被直接套在 <td> 上。那一格于是丢掉
    table-cell 布局（实测 display=block）、再被 320px 限宽，浏览器只好重新
    分配整张表的列宽——「必需标签」撑到 277px 空白、「建议轨」挤成 110px。
    当时全库 16 处，靠一条只认识 .t-desc 的守卫抓了 6 处漏网的。

    现在从 CSS 推导：凡是自带 display / max-width / min-width / width /
    position / overflow 的类，都不许出现在 <td class=…> 上——它们会改掉
    单元格的布局角色。纯字色、字族、对齐（.hint／.num／.r／.mono）不受限。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "frontend"
    css = (root / "css" / "app.css").read_text(encoding="utf-8")
    views = root / "js" / "views"

    # 有布局副作用的类（从 CSS 读出来，不手抄一份）
    risky = []
    for m in re.finditer(r"^\.([a-z][\w-]*)\{([^}]*)\}", css, re.M):
        name, body = m.group(1), m.group(2)
        if re.search(r"\b(display|max-width|position|overflow)\s*:", body):
            risky.append(name)
    assert "t-desc" in risky, "取样失败：.t-desc 应当被判为带布局属性"

    allowed = {"r", "num", "mono", "hint"}
    banned = [c for c in risky if c not in allowed]

    offenders = []
    for f in list(views.glob("*.js")) + list(views.rglob("models/*.js")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r'<td[^>]*class="([^"]*)"', line)
            if not m:
                continue
            hit = [c for c in m.group(1).split() if c in banned]
            if hit:
                offenders.append(f"{f.name}:{n} 把 {hit} 挂在 <td> 上")
    assert not offenders, ("这些单元格挂了会改布局角色的类（应在格内包一层 span）："
                          + "；".join(offenders))

def test_视图里的_window_监听必须成对解绑():
    """视图里挂在 window／document 上的监听，必须由自己解绑。

    为什么单列一条：视图的 mount 每次渲染都跑一遍，而 #view-root 的 innerHTML
    会被整块换掉——挂在**节点**上的监听随节点回收，挂在 **window** 上的不会。
    每渲染一次加一个、切走不解，人点几下就会有一串重复回调（旧闭包还拿着
    已经不在文档里的节点，写进去没有效果，但每次事件都白跑一遍）。

    2026-11-08 实测：全库 addEventListener 379 处，其中真正挂在 window／document
    上的只有 17 处；视图里只有 projects.js 的行菜单那两处，而且 arm/disarm 成对。
    所以这条守卫是**清单式**的：允许的写法写死，新加一处就得先回答它何时解绑。
    """
    from pathlib import Path

    views = Path(__file__).resolve().parents[2] / "frontend" / "js" / "views"
    allowed = {
        # ES 模块只初始化一次；监听不在 mount 中注册，不随切页叠加。
        # 草稿保存在模块中，离开创作页仍可能未保存，因此关闭窗口保护须跨视图保留。
        "writing.js": "模块初始化一次的 beforeunload，保护跨视图保留的未保存草稿",
        "asset-detail-form.js": "资产草稿变脏时注册 beforeunload，保存、放弃变更和视图卸载时解绑",
        "projects.js": "行菜单的 scroll/resize 由 armRowMenu 挂、disarmRowMenu 解",
        # 2026-11-11 审计 F-03：同一套写法搬到资产工坊。它原来是全站 5 处
        # 轮询里唯一没有 document.hidden 早退的一处（后台 7 秒实测 3 次请求）。
        # 这里的轮询有明确的 stopPoll()，
        # 计时器与监听在它里面一起收——startPoll 开头也会先 stopPoll。
        "asset-studio.js": "回前台补一拍的 visibilitychange，挂 document（不冒泡），"
                           "由模块级 visHandler 在 stopPoll 里与计时器成对解绑",
        # 同一轮（F-04）把 monitor.js 也补齐：它原来只有 hidden 早退，
        # 没有回前台补一拍——人切回来看到的还是离开那一刻的队列。
        "models/monitor.js": "回前台补一拍的 visibilitychange，挂 document（不冒泡），"
                      "由模块级 visHandler 在 stopPoll 里与计时器成对解绑",
    }

    offenders = []
    files = list(views.glob("*.js")) + list(views.rglob("models/*.js"))
    for f in files:
        if f.relative_to(views).as_posix() in allowed:
            continue
        text = f.read_text(encoding="utf-8")
        # 去掉注释行再找，避免注释里提到 window.addEventListener 被误判
        code = "\n".join(l for l in text.splitlines()
                         if not l.strip().startswith(("//", "*", "/*")))
        if f in (views / "monitor.js", views / "agents.js"):
            # 智能体与监控只允许下列唯一成对的可见性监听，定时器守卫另查后台静默。
            # 全站概览与管理员监控同名，分别检查，不能沿用管理员模块的免责清单。
            for action in ("add", "remove"):
                listener = f"document.{action}EventListener('visibilitychange', visibility);"
                assert code.count(listener) == 1, listener
                code = code.replace(listener, "", 1)
        if f.name == "audio-target.js":
            # 顶栏切集时旧表单立即停用。仅豁免路由卸载时由 AbortSignal 自动移除的这一处，
            # 缺少 signal、重复注册或新增其他监听仍须报错。
            code = code.replace("if (signal) window.addEventListener('app:refresh', sync, { signal });", "", 1)
        lifecycle = {
            "generate-live.js": (("pagehide", "suspend"), ("pageshow", "resume")),
            "pipeline.js": (("pagehide", "closeEs"), ("pageshow", "resumeStream")),
        }
        if f.name in lifecycle:
            # 只接受这一对随路由信号解绑的文档生命周期监听。漏绑、重复或缺少 signal 均失败。
            for event, handler in lifecycle[f.name]:
                listener = f"window.addEventListener('{event}', {handler}, {{ signal }});"
                assert code.count(listener) == 1, listener
                code = code.replace(listener, "", 1)
        if "window.addEventListener" in code or "document.addEventListener" in code:
            offenders.append(f.name)
    assert not offenders, (
        "这些视图往 window/document 上挂了监听但不在允许清单里："
        + "、".join(offenders)
        + "。要么改成挂节点、要么成对解绑、要么把理由写进 allowed 表")


def test_可点的重试按钮都必须接上线():
    """`util.errorBox()` 画的重试默认是**可点**的，两处都得有人接住。

    2026-11-10 整库审计逐文件普查得到的事实：
      * `errorBox(what, err, retry=true)` 第三参不显式给 `false` 时渲染
        `<button data-retry>`（可点）；给 `false` 才是 `disabled`，不用接。
      * **全站没有任何 `document`/容器级的 `[data-retry]` 委托**
        （`generate.js` 那两处是在它自己的表体上 `closest` 委托，
        且两处调用都显式传了 `false`），
        所以每个渲染它的视图都得自己绑。
      * 审计当时 `agents.js`(5 处)、`audio.js`(1 处)、`review.js`(1 处)、
        `composition.js`(1 处) 都只渲染不绑；`writing.js` 与
        `review-actions.js` 只在单数 `querySelector` 上绑了一颗，
        同屏第二张卡的按钮仍是死的。点了没反应、不发请求、不变灰、
        控制台也不报错——后端测试完全摸不到，因为它整个活在浏览器里。

    于是分两条判据（缺任何一条都会漏掉一类真 bug）：
      **A 同步渲染**：文件里有可点的 `errorBox` 出现在**返回 HTML 的模板**里
         （`return` / 模板插值），就必须存在**复数**接线
         `querySelectorAll('[data-retry]')`——单数只绑第一颗，
         同屏两张卡（`writing.js` 的 :1346 与 :1506）就漏一颗。
      **B 异步换节点**：`errorBox` 出现在 `innerHTML =`/`outerHTML =` 赋值里，
         mount 顶层那次绑不住它（节点是刚换上的、而且 mount 只跑一遍），
         必须在**同一函数往下几行内**看到接线。
    """
    import re

    views = FRONTEND / "js" / "views"
    files = list(views.glob("*.js")) + list(views.rglob("models/*.js"))

    def code_of(text: str) -> str:
        """注释行**置空而不是删掉**，好让报出来的行号就是文件里的行号。

        原来这里直接把这些行滤掉，于是断言里写的「第 252 行」是压缩后的序号，
        人照着行号去看会看到另一段代码——守卫测试给出的位置必须是可跳的。
        """
        return "\n".join("" if l.strip().startswith(("//", "*", "/*")) else l
                         for l in text.splitlines())

    call_re = re.compile(r"errorBox\(([^()]*)\)")
    plural_re = re.compile(r"querySelectorAll\(['\"][^'\"]*data-retry")
    async_re = re.compile(r"(innerHTML|outerHTML)\s*=.*errorBox\(")
    any_wire_re = re.compile(
        r"(?:querySelector(?:All)?\(|closest\()['\"]?[^)\]]*data-retry")

    def clickable_calls(text: str):
        """返回 [(行号, 是否可点)]：第三参显式 false 的不算死按钮。"""
        out = []
        for n, line in enumerate(text.split("\n"), 1):
            for m in call_re.finditer(line):
                args = [a.strip() for a in m.group(1).split(",")]
                out.append((n, not (len(args) >= 3 and args[2] == "false")))
        return out

    util = code_of((FRONTEND / "js" / "util.js").read_text())
    binder = util.split("export function bindRetryButtons(", 1)[1].split("\n}", 1)[0]
    assert plural_re.search(binder) and "addEventListener('click', refresh)" in binder
    offenders = []
    for f in files:
        code = code_of(f.read_text(encoding="utf-8"))
        calls = clickable_calls(code)
        if not any(ok for _, ok in calls):
            continue
        lines = code.split("\n")

        def is_async_swap(n: int) -> bool:
            """这一处 errorBox 是不是「换整块节点」那类。

            `holder.outerHTML = \'<div>\' + errorBox(...)` 是跨行拼的，
            所以只看当前行会把这类误判成模板那类（规则 A），
            给人一条方向不对的建议。往前看两行足够覆盖本仓两种写法。
            """
            for k in range(max(0, n - 3), n):
                if async_re.search(lines[k]) or re.search(
                        r"(innerHTML|outerHTML)\s*=", lines[k]):
                    return True
            return False

        # A：模板里的可点卡 -> 必须有复数接线
        tpl = [n for n, ok in calls
               if ok and not is_async_swap(n)]
        if tpl and not plural_re.search(code) and "bindRetryButtons(root, refresh)" not in code:
            offenders.append(
                f"{f.name}: 第 {tpl} 行在模板里画了可点重试，"
                f"但没有复数接线（单数只绑第一颗，同屏第二张卡就是死的）")

        # B：异步换节点画的可点卡 -> 同函数内几行必须接线
        for n, ok in calls:
            if not ok or not is_async_swap(n):
                continue
            window = "\n".join(lines[n - 1:n + 11])
            if not any_wire_re.search(window):
                offenders.append(
                    f"{f.name}: 第 {n} 行用 innerHTML/outerHTML 换了整块节点再画"
                    f"可点重试，紧接着没绑——mount 顶层那次绑不到新节点")
    assert not offenders, (
        "这些重试按钮点了没有任何反应（静默失败）：\n  "
        + "\n  ".join(offenders)
        + "\n要么绑上（本仓做法：mount 顶层用复数 querySelectorAll，"
          "异步换节点的在渲染后立刻绑新节点），"
          "要么确认这里不该给重试、显式传 `false`")


def test_云端提交必须入口即置busy否则连点会双份计费():
    """`generate.js` 的 `submitJob` 必须在**任何 await 之前**挡住第二次点击。

    2026-11-10 审计实测的真 bug：原来 `btn.disabled = true` 写在
    `await api.precheckShot(...)` **之后**（原 :1575，改后见文件），也就是
    从点击到按钮变灰之间隔着一整趟网络往返。窗口期内连点两下，两趟都跑到底，
    于是 `api.submitJob` 被调用两次——而这条路径正是「云端要勾选确认按供应商
    计费」的那条，**重复提交就是重复花钱**。本地轨重复提交只是多一条废作业。

    这条是浏览器行为，后端测试摸不到（它整个活在点击与网络往返之间），
    所以只能在这里做源码结构检查。判据三条，缺一条就漏一类真 bug：

      A **入口置位**：函数体里第一个 `await` 之前必须出现 busy 守卫与置位。
        只把 `disabled` 提前到 `await` 前还不够——按钮还没变灰的那一下点击
        仍然排进了事件队列，变量守卫才是硬的。
      B **提前返回有兜底**：函数里有多处 `return`（没选项目、没写提示词、
        没有槽位、云端数量/单价/来源没填、没勾确认、预检阻塞，共 6 处）。
        任一提前 return 若不复位 busy，这个弹窗的提交按钮就**永久变灰**，
        人只能刷新整页。所以必须有 `finally` 复位。
      C **不能只靠按钮 disabled**：`disabled` 在同一次事件循环里挡不住已经
        排队的第二个 handler，必须有一个模块级布尔位。
    """
    views = FRONTEND / "js" / "views"
    entry = (views / "generate.js").read_text(encoding="utf-8")
    assert "createJobSubmit({" in entry and "addEventListener('click', submitJob)" in entry
    raw = (views / "generate-submit.js").read_text(encoding="utf-8")
    # **必须先去掉注释行**：上面那段说明里就写着 `if (submitBusy) return;` 这几个
    # 字符，不去注释的话断言会被自己的注释满足（这条测试第一版就是这么假绿的）。
    # 置空而不删行，报出来的行号才和文件一致。
    src = "\n".join("" if l.strip().startswith(("//", "*", "/*")) else l
                    for l in raw.splitlines())
    start = src.index("async function submitJob()")
    # 函数到下一个同缩进 `}` 为止（下一行以 `    }` 开头）
    body_lines = []
    for line in src[start:].split("\n")[1:]:
        if line == "    }":
            body_lines.append(line)
            break
        body_lines.append(line)
    body = "\n".join(body_lines)
    assert "api.submitJob" in body, "定位错了函数？submitJob 里没有 api.submitJob"

    first_await = body.find("await ")
    assert first_await > 0, "submitJob 里没有 await？"
    head = body[:first_await]

    # A：入口守卫 + 置位都在第一个 await 之前
    assert re.search(r"if\s*\(\s*submitBusy\s*\)\s*return\s*;", head), (
        "submitJob 的第一个 await 之前没有 `if (submitBusy) return` —— "
        "从点击到按钮变灰之间的第二下点击会再提交一条作业；"
        "云端那条路径重复提交＝重复计费")
    assert re.search(r"submitBusy\s*=\s*true", head), (
        "submitJob 没有在第一个 await 之前把 busy 置 true")

    # B：提前 return 必须有 finally 兜底
    assert "finally" in body, (
        "submitJob 里有多处提前 return，却没有 finally 复位 busy —— "
        "任何一条校验不通过（没选项目、没写提示词…）都会让提交按钮永久变灰")
    tail = body[body.rindex("finally"):]
    assert re.search(r"submitBusy\s*=\s*false", tail), (
        "finally 里没有把 submitBusy 复位")

    # C：模块级声明（放在 mountMonitor 的作用域里，与 drawerBusy 同层）
    assert re.search(r"let\s+submitBusy\s*=\s*false", src), (
        "submitBusy 没有模块级声明，运行时会 ReferenceError")


def _call_args(code: str, open_paren: int) -> str:
    """从 '(' 起做括号配对，取出这一次调用的实参文本。

    只做配对、不解析 JS：判据要的是"守卫在不在这个回调**里面**"，
    整份文件 grep 一下 document.hidden 会把守卫写在别处也算过。
    跳过字符串与模板里的括号，避免 f('a)b') 把深度带歪。
    """
    depth = 0
    quote = ""
    i = open_paren
    while i < len(code):
        ch = code[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return code[open_paren + 1:i]
        i += 1
    raise AssertionError("括号没配上：扫描口径与源码写法脱节了，先修判据再看结论")


def _handler_body(code: str, args: str, at: int) -> str:
    """取出监听回调的**函数体**，实参是内联函数还是变量名都认。

    为什么必须认变量名：成对解绑的写法**要求**先把闭包记在模块级变量里
    （removeEventListener 得拿到同一个引用），于是源码长这样：
        visHandler = () => { if (... || document.hidden) return; ... };
        document.addEventListener('visibilitychange', visHandler);
    只看实参文本就只拿到 "visHandler" 五个字母，守卫在别处——
    合规的写法反而被判成缺守卫。这里顺着赋值找回函数体。
    """
    parts = args.split(",", 1)
    ref = parts[1].strip() if len(parts) > 1 else ""
    if not re.fullmatch(r"[A-Za-z_$][\w$]*", ref):
        return args                      # 内联箭头/function，实参里就是函数体
    assigns = [m for m in re.finditer(r"\b" + re.escape(ref) + r"\s*=\s*(?!=)", code)
               if m.start() < at]
    if not assigns:
        return args
    start = code.index("{", assigns[-1].end())
    depth = 0
    for i in range(start, len(code)):
        if code[i] == "{":
            depth += 1
        elif code[i] == "}":
            depth -= 1
            if depth == 0:
                return code[start:i + 1]
    return args


def test_轮询必须让开后台标签页并成对解绑():
    """全站每一处 setInterval 都要让开后台标签页，并在回前台补一拍。

    **这条守卫自己不许写死文件名。** 它的前身只读 generate.js 与
    notifications.js 两份，于是 2026-11-11 审计 F-03 那一处
    （asset-studio.js 每 3 秒一发、后台照跑）在门禁全绿的情况下活了很久：
    判据覆盖的是"我记得的两处"，不是"站上真实存在的每一处"。
    现在改成 rglob 全量枚举——新增一个轮询就自动进判据，
    不需要谁记得回来加一行。枚举结果同时断言非空：
    扫不到任何 setInterval 说明扫描口径坏了，而不是全站没有轮询。

    判据分三段，各自防一种退化：
      A 每个轮询回调**里面**必须有 document.hidden 提前 return；
      B 同一份模块必须有 visibilitychange 回前台补一拍，且那个回调里
        也要判 hidden（否则切到后台时这一下照样发）；
      C 模块只要有 clearInterval 这条拆卸路径，挂 document 的监听就必须
        在那条路上成对解绑——visibilitychange 只在 document 上派发、
        不冒泡，#view-root 换页时仍在 body 里，isConnected 挡不住。
        没有拆卸路径的（app.js 的 worker 心跳，整个应用周期只挂一次）
        不要求解绑，但 A、B 照旧。
    """
    js = FRONTEND / "js"
    sites = []
    for f in sorted(js.rglob("*.js")):
        code = code_lines(f.read_text(encoding="utf-8"))
        if "setInterval(" in code:
            sites.append((f.relative_to(js).as_posix(), code))
    assert sites, ("一处 setInterval 都没扫到——是扫描口径坏了，"
                   "不是全站真的没有轮询；先修判据")

    # 条件里允许一层嵌套括号：视图写的是 if (!alive('#as-cands') || document.hidden)，
    # [^)]* 会在 alive(...) 的那个右括号处停下，于是合规的写法被误报成缺守卫。
    _COND = r"(?:[^()]|\([^()]*\))*"
    hidden_guard = re.compile(r"if\s*\(" + _COND + r"document\.hidden" + _COND + r"\)\s*return")
    bad = []
    for rel, code in sites:
        # A：逐个回调取实参，守卫必须在回调体内
        for m in re.finditer(r"setInterval\(", code):
            args = _call_args(code, m.end() - 1)
            if not hidden_guard.search(args):
                bad.append(f"{rel} 的 setInterval 回调里没有 document.hidden 提前 return")

        # B：回前台补一拍，且补拍回调自己也要让开后台
        vis = list(re.finditer(r"addEventListener\(\s*['\"]visibilitychange['\"]", code))
        if not vis:
            bad.append(f"{rel} 只跳过、没有 visibilitychange 回前台补一拍"
                       "（人切回来看到的是离开那一刻的旧数据）")
        for m in vis:
            args = _handler_body(code, _call_args(code, code.index("(", m.start())), m.start())
            if not hidden_guard.search(args):
                bad.append(f"{rel} 的 visibilitychange 回调里没有 document.hidden 判断")

        # C：有拆卸路径就必须成对解绑
        removed = len(re.findall(r"removeEventListener\(\s*['\"]visibilitychange['\"]", code))
        if "clearInterval" in code and removed < len(vis):
            bad.append(f"{rel} 挂了 {len(vis)} 处 visibilitychange 只解绑 {removed} 处："
                       "有 clearInterval 这条拆卸路径就要一起收，"
                       "否则切十个来回叠十份监听")
    assert not bad, "后台轮询纪律没守住：\n  - " + "\n  - ".join(bad)


def test_抽屉重画必须保住_details_展开态():
    """抽屉每 3 秒整块重绘，展开着的 `<details>` 会被缩回去。

    2026-11-10 审计实测：`loadDrawer()` 里 `drawerBody.innerHTML = drawerHtml(...)`，
    而抽屉里的「实际命令（argv 数组…）」正是 `<details class="cmd-details">`
    （`commandHtml`）。展开态住在 DOM 属性里，整块换掉就没了——人刚点开的那一节
    每 3 秒自动缩回去，作业跑得越久（本地视频几分钟）越像界面抽风。

    判据：重绘前把 `details` 的 `open` 下标记下来，画完按下标恢复。
    纯文本扫描（前端没有 JS 测试框架），但足以钉住"有没有这段恢复逻辑"。
    """
    gen = (FRONTEND / "js" / "views" / "generate.js").read_text(encoding="utf-8")
    code = "\n".join("" if l.strip().startswith(("//", "*", "/*")) else l
                     for l in gen.splitlines())
    idx = code.index("drawerBody.innerHTML = drawerHtml(")
    before = code[max(0, idx - 900):idx]
    after = code[idx:idx + 700]
    assert "querySelectorAll('details')" in before or 'querySelectorAll("details")' in before, (
        "重画抽屉之前没有记下哪些 details 是展开的")
    assert re.search(r"\.open\s*=\s*true", after), (
        "重画抽屉之后没有恢复 details 的展开态")


def code_lines(text: str) -> str:
    """去掉整行注释，只留代码行。

    前端没有 JS 测试框架，这些守卫是文本扫描；注释里常引用旧写法
    （"原来是 items.filter…"），不去掉就会把自己的说明当成违规证据。
    """
    return "\n".join("" if l.strip().startswith(("//", "*", "/*")) else l
                     for l in text.splitlines())


def test_通知未读数必须取服务端字段():
    """未读数只能用服务端那条独立 COUNT，不能在前端 filter 列表自己数。

    2026-11-11 审计实测：notifications.js 文件头第 1 条纪律写着"未读数以接口
    为准，不在前端自己数"，而 render() 里恰恰是
    items.filter(x => !x.read).length。列表被 limit 截断，于是造 45 条未读时
    服务端给 unread=45 / items=30，页脚显示"30 条未读"，「全部已读」的启用
    判据也跟着少算。真浏览器验收（tools/_verify_bell.py --reverse）：改回
    自己数，150 条未读那屏显示"100 条未读"、45 未读+80 已读那屏显示
    "20 条未读"——两处都少报。

    判据钉住两件事（缺一条都还能退化）：
      A render 的 unread 是**参数**，不是函数体里算出来的；
      B 调用处把 payload?.unread 传进去。
    注意不禁止 items.filter 本身——截断提示需要数"列表里有几条未读"，
    那是另一个量（判要不要提示），不是角标口径。
    """
    notif = (FRONTEND / "js" / "notifications.js").read_text(encoding="utf-8")
    code = code_lines(notif)
    assert re.search(r"function\s+render\s*\(\s*menu\s*,\s*dot\s*,\s*unread\s*,\s*counts\s*\)", code), (
        "render 没有把 unread 当参数收进来，仍在函数体里自己数")
    # **不能只禁 const/let**（2026-11-11 变异验证抓到的假绿）：参数已经叫
    # unread，退化写法是裸赋值 `unread = items.filter(...)`，带 const|let 的
    # 正则放它过去。这里禁的是"任何对 unread 的赋值来自 items.filter"。
    # 前面的 (?<![\w$]) 是为了不误伤 shownUnread = items.filter(...)——
    # 那一行是截断提示要用的另一个量，是合法的。
    assert not re.search(r"(?<![\w$])unread\s*=\s*items\.filter", code), (
        "又在用 items.filter 算 unread：列表被 limit 截断时会少报未读数")
    assert re.search(r"render\(\s*menu\s*,\s*dot\s*,\s*unread\s*,\s*payload\.job_counts\s*\)", code), (
        "调用处没有把服务端 unread 传给 render")
    assert re.search(r"unread\s*=\s*payload\?\.unread", code), (
        "unread 不是从 payload.unread 取的")


def test_通知面板必须取到后端上限():
    """打开面板时要传 limit，否则第 31 条起的通知在界面上根本到不了。

    2026-11-11 审计：后端 Query(30, ge=1, le=100) 早就支持到 100，
    而 api.notifications(unreadOnly) 写死不带 limit，面板永远只有 30 条，
    且没有翻页、没有"加载更多"。真浏览器验收：造 150 条未读，
    修复前面板 30 行、修复后 100 行（后端上限）。

    判据：api 那一层能收 limit 并拼进 query；面板打开时传的是上限常量。
    角标那一轮不传（只要计数，不要正文）——方向由 !menu 决定，
    与 test_通知角标轮询不要拉全量正文 那条互为两面。
    """
    api = (FRONTEND / "js" / "api.js").read_text(encoding="utf-8")
    notif = (FRONTEND / "js" / "notifications.js").read_text(encoding="utf-8")
    assert re.search(r"notifications:\s*\(\s*unreadOnly\s*,\s*limit\s*,\s*viewerId\s*\)", api), (
        "api.notifications 收不下 limit，面板拿不到 30 条以外的通知")
    assert "limit: String(limit)" in api, "limit 没有拼进 query"
    assert re.search(r"const\s+LIMIT\s*=\s*100\b", notif), (
        "面板没有取满后端上限 100（le=100）")
    assert re.search(r"api\.notifications\(\s*!\s*menu\s*,\s*menu\s*\?\s*LIMIT", notif), (
        "打开面板时没有传 LIMIT")
    # 截断要明说：判据是"未读有没有全列出来"，不是 unread > items.length
    # （已读也占名额，那个写法会漏报——实测 45 未读 + 80 已读时漏）。
    assert re.search(r"truncated\s*=\s*shownUnread\s*<\s*unread", notif), (
        "截断提示的判据错了：已读占名额时会漏报还有未读没列出来")
    assert "bell-trunc" in notif, "截断了却没有在面板里说明"


def test_通知角标轮询不要拉全量正文():
    """菜单关着时只要未读数，不必把 30 条正文拉回来。

    2026-11-10 审计：角标用的是 `payload.unread`——服务端独立那条 COUNT 查询
    （`notifications.py:190-196`），与 `items` 长度无关。菜单关着的每一轮轮询把
    30 条正文拉回来、赋值给 `items`、然后没人看，下一次又被覆盖。
    `api.notifications(true)` 走 `unread_only=true`，`unread` 仍是全量未读数，
    角标口径不变。

    但**只在菜单关着时省**：菜单开着必须拉全量，否则已读通知会从眼前消失
    （`:166` 点条目后 `:175` 还要 `items.find` 找到那一条）。判据钉住这个方向。
    """
    notif = (FRONTEND / "js" / "notifications.js").read_text(encoding="utf-8")
    code = "\n".join("" if l.strip().startswith(("//", "*", "/*")) else l
                     for l in notif.splitlines())
    # 第一参仍必须是 !menu（方向不变）；第二参是 2026-11-11 加的 limit，
    # 见 test_通知面板必须取到后端上限。这里只钉方向，不钉参数个数。
    assert re.search(r"api\.notifications\(\s*!\s*menu\s*[,)]", code), (
        "菜单关着时没有走 unread_only，仍在拉全量正文")
    assert "payload?.unread" in code, (
        "角标没有读服务端独立返回的 unread 字段")


def test_资产类型中文名只有一份且与后端一致():
    """同一个 `character` 在资产这两屏必须都叫「角色」。

    2026-11-10 裁决时的实测冲突：服务端权威 `schemas/enums.py` 的
    `ASSET_KINDS` 写的是「角色」，`assets.js`／`writing.js`／`asset-detail.js`
    也都是「角色」，唯独 `asset-studio.js` 与 `asset-triage.js` 自己写了一份
    「人物」。同一件东西在「资产创作」和「资产库」里叫两个名字，人对着两屏
    会以为不是一类。

    注意判据只扫**资产类型**这一层，不是把全仓的「人物」都判死：
    「人物档案」是 `character_profile`（后端 `ASSET_GEN_OPERATIONS` 叫
    「人物文字设定」）——那是 asset 的附属文本，不是资产类型，沿用自己说法是对的。
    所以这里锚的是 `{ character: '…' }` / `['character', '…']` 这种**类型映射**，
    扫不到自然语言里正常使用"人物"的地方。
    """
    import schemas.enums as backend_enums

    js = (FRONTEND / "js" / "enums.js").read_text(encoding="utf-8")
    table = _js_object_literal(js, "ASSET_KIND_LABELS =")
    assert table == {k: f"'{v}'" for k, v in backend_enums.ASSET_KINDS.items()}, (
        f"ASSET_KIND_LABELS 与后端 ASSET_KINDS 不一致："
        f"前端 {table}／后端 {backend_enums.ASSET_KINDS}")

    # 视图里不许再自己写一份资产类型译名（抄一份就又会分叉）
    offenders = []
    views = FRONTEND / "js" / "views"
    for f in list(views.glob("*.js")) + list(views.rglob("models/*.js")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip().startswith(("//", "*", "/*")):
                continue
            if re.search(r"\{[^}]*\bcharacter\s*:\s*'[^']*[一-鿿]", line) or \
               re.search(r"\[\s*'character'\s*,\s*'[^']*[一-鿿]", line):
                offenders.append(f"{f.name}:{n}: {line.strip()[:70]}")
    assert not offenders, (
        "这些行又本地写了一份资产类型译名，改成从 `enums.js` 的 "
        "ASSET_KIND_LABELS 取：\n  " + "\n  ".join(offenders))


def test_mypy_门禁真的在检查而不是空转():
    """全业务源码和未标注函数体必须被实际检查，跨模块错误不能静默。

    2026-11-10 加这一层时踩过的同类风险的现实版本：本仓 `ruff` 那条
    `test_测试里不再引用未定义的变量名` 在 venv 没有 ruff 时一直
    `pytest.skip`，装上前从未真跑过（装上后立刻抓到一条既有的 F821）。
    静态检查最容易变成"配好了、看着绿、其实什么都没查"。

    所以这条做两件事，缺一条都可能是空转：
      A 对比实际源码与 mypy 源发现结果，不允许遗漏业务文件或使用 silent/ignore_errors；
      B 临时在 schemas 和根目录未标注函数体中各放一个错误，两者都必须报出。
        这才是"它在检查"的证据，而不是"它退出了 0"。
    """
    import subprocess
    import sys

    root = BACKEND          # app/backend：pyproject.toml 与 schemas/ 都在这
    conf = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.mypy]" in conf, "pyproject.toml 里没有 [tool.mypy] 段"
    import tomllib
    from mypy.find_sources import create_source_list
    from mypy.options import Options
    cfg = tomllib.loads(conf)["tool"]["mypy"]
    assert cfg["files"] == ["."], "全仓类型门禁必须递归覆盖业务目录"
    assert cfg.get("follow_imports", "normal") == "normal", "不允许静默或跳过跨模块错误"
    assert not cfg.get("ignore_errors", False)
    assert not cfg.get("ignore_missing_imports", False), "内部缺失导入不允许全局忽略"
    assert cfg["check_untyped_defs"] is True
    for override in cfg.get("overrides", []):
        assert not override.get("ignore_errors", False)
        assert override.get("follow_imports", "normal") == "normal"
    options = Options()
    options.exclude = cfg.get("exclude", [])
    discovered = {Path(item.path).resolve() for item in create_source_list(
        [str(root / entry) for entry in cfg["files"]], options)}
    ignored = {"tests", "data", "migrations", ".venv", "__pycache__"}
    expected = {p.resolve() for p in root.rglob("*.py")
                if not set(p.relative_to(root).parts) & ignored}
    assert expected <= discovered, f"这些业务文件未被检查：{expected - discovered}"
    assert not any("tests" in p.relative_to(root).parts for p in discovered)

    # B：探针。写进 schemas/ 再删掉——用 try/finally 保证不留下文件
    probe = root / "schemas" / "_mypy_probe_tmp.py"
    runtime_probe = root / "_mypy_runtime_probe_tmp.py"
    try:
        probe.write_text('x: int = "这明明是字符串"\n', encoding="utf-8")
        runtime_probe.write_text('import _round3_missing_internal_module\ndef untyped():\n    value: int = "wrong"\n    return value\n', encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "mypy"],
            cwd=root, capture_output=True, text=True, timeout=300)
        if proc.returncode == 1 and "No module named mypy" in proc.stderr:
            pytest.skip("这台机器没装 mypy（开发依赖，见 requirements-dev.txt）")
        assert proc.returncode != 0, (
            "往 schemas/ 里塞了一个类型错误，mypy 仍然退出 0 —— "
            "这层门禁在空转（要么没扫到，要么配置把错误吞了）")
        assert "_mypy_probe_tmp.py" in (proc.stdout + proc.stderr), (
            f"mypy 报了错但不是探针文件，说明它没在查 schemas/：{proc.stdout[:300]}")
        assert "_mypy_runtime_probe_tmp.py" in (proc.stdout + proc.stderr), (
            "根目录未标注函数体的类型错误没有被检出")
        assert "_round3_missing_internal_module" in proc.stdout, "业务缺失导入被静默忽略"
    finally:
        probe.unlink(missing_ok=True)
        runtime_probe.unlink(missing_ok=True)


def test_二级菜单标签统一四字():
    """全站二级菜单标签统一四个汉字（2026-11-11 用户定）。

    为什么值得一条用例：子页名是**界面上的导航骨架**，长短混排看着像没做完
    （「配音」「成片」「运行」挨着「文档审核」「证据快照」）。而且它一改就要
    同步改**两处**——`modules.js` 的 `subs`（侧栏）与各视图自己的
    `SUBS`/`TABS`（页内页签）。只改一处会出现"侧栏叫 A、页内叫 B"，
    界面上没人会报错，但两处点进去看到的名字对不上。

    例外：**智能体中心整页保留原样**（用户明说不动）——它的
    「智能体总览」「智能体配置」是五字，压成四字会丢掉"体"这个主体词。

    实现说明：**不调 node**（本仓前端是零构建，CI 里没有 node，装了也不用）。
    直接读 `modules.js` 源码、按正则取每个模块的 `subs: [...]`。`subs: []`
    表示没有二级页，跳过。
    """
    import re

    root = Path(__file__).resolve().parents[3]
    src = (root / "app/frontend/js/modules.js").read_text(encoding="utf-8")

    # 每个模块从 `id: 'xxx'` 到下一个 id 之前算一段，段内的 subs 归属它
    entries = list(re.finditer(r"id:\s*'([a-z-]+)'", src))
    EXEMPT = {"agents"}          # 用户明确保留原样的那一页
    HAN = re.compile(r"[\u4e00-\u9fff]")
    bad = []
    checked = 0
    for i, m in enumerate(entries):
        mid = m.group(1)
        end = entries[i + 1].start() if i + 1 < len(entries) else len(src)
        chunk = src[m.start():end]
        subs_m = re.search(r"subs:\s*\[([^\]]*)\]", chunk)
        if not subs_m or mid in EXEMPT:
            continue
        labels = re.findall(r"'([^']+)'", subs_m.group(1))
        for label in labels:
            checked += 1
            if len(HAN.findall(label)) != 4:
                bad.append(f"{mid}:{label}({len(HAN.findall(label))}字)")

    assert checked >= 15, f"只解析到 {checked} 个子页标签，正则大概失效了"
    assert not bad, (
        "二级菜单标签应统一四字，以下不合规：" + "、".join(bad)
        + "。改的时候记得 modules.js 的 subs 与各视图自己的 SUBS/TABS 要一起改，"
          "只改一处会出现侧栏与页内名字不一致。")


def test_模板字符串里的注释不能出现反引号():
    """前端模板里的 HTML 注释**绝不能出现反引号**（2026-11-11 连踩两次）。

    前端视图用标签模板拼 HTML，注释也写在模板里面。反引号会**提前闭合模板
    字面量**，后面的 HTML 文本就被当成 JS 执行——报错五花八门（一次是
    `actions is not a function`、一次是 `Unexpected identifier 'auto'`），
    而 `js_load_check` 只在语法彻底坏掉时才发现，第一次那个语法恰好合法，
    于是所有自动门禁都绿、页面白屏，只有真浏览器点进去才看得见。

    判据：逐个模板文件，把反引号**成对**消除后剩下的奇数窗口里不许有
    `<!-- ... -->` 注释块里含反引号的情况。实现上取简单可靠的一条：
    源码里出现 `<!--` 到 `-->` 之间的内容，若含反引号就报错。
    """
    import re

    root = Path(__file__).resolve().parents[3]
    js_dir = root / "app/frontend/js"
    bad = []
    for f in sorted(js_dir.rglob("*.js")):
        src = f.read_text(encoding="utf-8")
        for m in re.finditer(r"<!--(.*?)-->", src, re.S):
            if "`" in m.group(1):
                line = src[:m.start()].count("\n") + 1
                snippet = m.group(1).strip().split("\n")[0][:50]
                bad.append(f"{f.relative_to(root)}:{line} {snippet}")
    assert not bad, (
        "这些 HTML 注释里含反引号，会提前闭合模板字面量、把后面的 HTML 当 JS 执行："
        + "；".join(bad))


def test_铃铛菜单必须是真菜单而不是只有_role_属性():
    """声明了 `role="menu"` 就要有菜单的行为，否则不如不声明。

    2026-11-11 审计 F-05：`index.html:195` 的铃铛面板写着 `role="menu"`，
    而 `render()` 画出来的每一行都是裸 `<button>`、没有一个 `menuitem`；
    键盘只有 Esc 能关，方向键完全没接。读屏软件读到"菜单"之后会按菜单
    的交互去试（上下键、Home/End、焦点在项之间走），一试全无反应——
    这比老老实实说"这是一个普通弹层"更糟。

    判据不是"有没有 role 这个词"（原来就有），而是：
      A 面板里画出来的项带 `role="menuitem"`；
      B 有方向键处理，且 Home/End 到两端；
      C 打开时把焦点送进菜单——不移焦点的话方向键没有起点；
      D 这个 keydown 与其它 document 监听一样成对解绑。
    """
    notif = code_lines((FRONTEND / "js" / "notifications.js").read_text(encoding="utf-8"))
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")

    assert re.search(r'id="bell-menu"[^>]*role="menu"', html), (
        "铃铛面板不再声明 role=menu 了？若是有意改成普通弹层，"
        "把这条守卫一起改掉，别只删属性")

    # A：画出来的项要是 menuitem
    assert re.search(r'role=\\?"menuitem\\?"[^>]*class=\\?"bell-item', notif), (
        "铃铛面板的条目没有 role=menuitem，读屏软件不知道这些是可选项")

    # B：方向键 + Home/End
    for key in ("ArrowDown", "ArrowUp", "Home", "End"):
        assert key in notif, (
            "铃铛菜单没有处理 " + key + "，键盘打开之后只能靠 Tab 一个个挪")
    assert re.search(r"\.focus\(\)", notif), "方向键只挪高亮不移焦点，读屏软件跟不上"

    # C：打开时把焦点送进菜单
    assert re.search(r"menuItems\(\)\[0\]\?\.focus\(\)", notif), (
        "打开菜单没有把焦点送进去：方向键没有起点，读屏软件仍停在触发按钮上")

    # D：成对解绑
    # B2：光有处理函数不算，得真的挂上去（拆掉 addEventListener 时上面那些
    #     关键词还在，只查关键词会假绿——2026-11-11 变异测试实测漏过这一种）
    assert re.search(r"addEventListener\(\s*['\"]keydown['\"]\s*,\s*keyNavHandler", notif), (
        "方向键处理函数写好了却没挂到 document 上（或挂了别的引用）")
    assert re.search(r"removeEventListener\(\s*['\"]keydown['\"]\s*,\s*keyNavHandler", notif), (
        "挂了 keydown 却没有成对解绑：会话过期后重登会再挂一份，"
        "一次方向键走两格")


def test_通知面板的空态也要能被焦点访问():
    """菜单里没有任何条目时（0 条通知），打开后必须还有可以落焦点的东西。

    2026-11-11 审计 F-05 的连带项：空态原来是一个裸 `<div>没有通知</div>`。
    菜单打开、焦点送进去，却没有任何可聚焦项——焦点会掉回 body，
    此时 Esc 之外的键（包括方向键）全部落空。给空态一个 menuitem 身份
    加 tabindex=-1，焦点就有地方可去，读屏软件也能读到"没有通知"。
    """
    notif = code_lines((FRONTEND / "js" / "notifications.js").read_text(encoding="utf-8"))
    assert re.search(r'bell-empty"[^>]*role=\\?"menuitem', notif), (
        "通知空态没有 menuitem 身份：0 条通知时打开面板，焦点无处可去")
    assert re.search(r'bell-empty"[^>]*tabindex=\\?"-1', notif), (
        "通知空态没有 tabindex=-1，程序化 focus() 落不上去")



def test_视图必须按需加载而不是首屏全量():
    """首屏只为画总览，不该把 15 个视图模块全下下来。

    2026-11-11 审计 F-06：`views/index.js` 原来是 15 个静态 import，
    首屏 43 个模块、约 1.0 MB（未压缩）——写作、生成、成片、模型中心
    那几页一两百 KB 的代码，在看「总览」的时候一个字符也用不上，
    却要全部下载 + 解析完才能出首屏。

    判据分三段：
      A 注册表里不许再有静态 import（`from './xxx.js'` 那种）；
      B 每个视图都有一条 `() => import('./xxx.js')` 的懒加载入口——
        **写成函数**，不能是 `import('./x.js')` 直接返回的 Promise：
        模块顶层的 import() 会在加载时就发出去，等于回到全量；
      C 视图对象要按 key 缓存，不能每次渲染都重新 load 一份——
        视图文件里的 module 级状态（记 visibilitychange 闭包的那个变量）
        必须跨渲染保持同一个，否则旧的那份永远解绑不掉。

    数量也对齐：注册表里的视图数必须等于 modules.js 里的模块数——
    加了新页却忘了加懒加载入口，会在打开那一页时白屏。
    """
    reg = code_lines((FRONTEND / 'js' / 'views' / 'index.js').read_text(encoding='utf-8'))
    mods = (FRONTEND / 'js' / 'modules.js').read_text(encoding='utf-8')

    # A：不许再静态 import 视图
    static = re.findall(r"^import\s+\w+\s+from\s+'\./[\w-]+\.js'", reg, re.M)
    assert not static, (
        '视图注册表又变回静态 import 了，首屏会把所有页都拉下来：' + str(static))

    # B：每个条目都是 `() => import('./x.js')`
    loaders = re.findall(r"\(\s*\)\s*=>\s*import\(\s*'\./([\w-]+)\.js'\s*\)", reg)
    assert len(loaders) >= 10, (
        '懒加载入口只有 %d 条，注册表看起来不完整' % len(loaders))
    bare = re.findall(r"(?<!=>\s)import\(\s*'\./[\w-]+\.js'\s*\)\s*,\s*$", reg, re.M)
    assert not bare, '写成 import() 直接返回 Promise 了，加载时就会发请求：' + str(bare)

    # C：按 key 缓存
    assert re.search(r'cache\.has\(key\)', reg), (
        '没有按 key 缓存视图对象：每次渲染都会重新取一份模块，'
        '视图里 module 级的状态（visibilitychange 闭包）会越积越多')
    assert re.search(r'cache\.set\(key', reg), '取了模块却没有放进 cache'

    # 数量对齐：modules.js 里注册了几个模块，就要有几条懒加载入口
    ids = re.findall(r"^\s*id:\s*'([\w-]+)'", mods, re.M)
    assert ids, 'modules.js 里没读到模块 id，扫描口径变了'
    missing = [i for i in ids if i not in reg]
    assert not missing, '这些模块在注册表里没有懒加载入口，点开会白屏：' + str(missing)



def test_启动本机引擎的配方必须是常量且只认回环():
    """「启动服务」按钮（2026-11-11 加）是唯一会真的 `subprocess.Popen` 的接口。

    它存在的理由很小（省掉去终端拉服务那一步），但破坏面很大：一旦配方能接受
    请求里传来的路径，这条接口就成了通用的命令执行。`0040_engine_instance.sql:34`
    那句「地址或可执行入口这一格会变成任意命令的注入口（CR-001 明令禁止）」
    说的就是这件事——所以这条守卫钉的不是"功能在不在"，是那几道不许松的口子：

      A 配方是常量表，且按 engine_code 查；查不到必须拒绝，不许兜底；
      B 配方里不许出现 shell 包装或插值（`sh -c` / `{}` / `$`）；
      C 路由必须校验来源是回环——`FASTVIDEO_HOST=0.0.0.0` 那种部署下
        「点一下在你机器上起进程」是越权的；
      D 起之前必须复探一次（已在跑就不重复启动），起之后必须再探一次
        （「进程起来了」与「端口答话了」是两件事）。

    这些行为都有测试（`test_engine_launch.py` 8 条 + 变异 5/5），这条只是
    把它们钉在源码层：测试被删掉时它还在。
    """
    mod = (BACKEND / "engine_launch.py").read_text(encoding="utf-8")
    router = (BACKEND / "routers" / "model_center.py").read_text(encoding="utf-8")
    mod_code = code_lines(mod)

    # A：常量配方 + 查不到就拒绝
    assert re.search(r"^RECIPES\s*(:\s*dict\[str, dict\])?\s*=\s*\{", mod_code, re.M), (
        "启动配方表不见了：这个接口的全部安全性建立在「命令是常量」上")
    assert "def recipe_for(" in mod_code, "没有按 engine_code 查配方的那一步"
    assert "没有内置启动配方" in mod_code, (
        "查不到配方时没有明确拒绝——留了兜底就等于可以执行未登记的命令")

    # B：不许 shell 包装、不许插值
    argv_lines = [l for l in mod_code.splitlines() if '"argv":' in l]
    assert argv_lines, "配方表里一条 argv 都没有，扫描口径变了"
    for line in argv_lines:
        for banned in ("sh", "bash", "zsh"):
            assert f'"{banned}"' not in line, (
                f"配方用 {banned} 包了一层：这会把注入面打开 → {line.strip()}")
    recipe_block = mod_code[mod_code.index("RECIPES"):mod_code.index("WAIT_SECONDS")]
    for token in ("{", "}", "$"):
        body = recipe_block.replace("RECIPES: dict[str, dict] = {", "")
        # 只检查 argv 值里有没有插值，不检查表本身的括号
        for line in body.splitlines():
            if '"argv":' in line:
                assert token not in line.split("[", 1)[-1], (
                    f"配方里出现了插值 {token!r}：命令必须是写死的常量 → {line.strip()}")

    # C：回环校验
    assert re.search(r"LOOPBACK\s*=\s*frozenset\(", mod_code), "回环来源清单不见了"
    assert re.search(r"if\s+client\s+not\s+in\s+engine_launch\.LOOPBACK\s*:", router), (
        "启动路由没有校验请求来源是回环：开放到局域网时谁都能在你机器上起进程")
    assert "status_code=403" in router[router.index("def launch_engine("):
                                router.index("def launch_engine(") + 2000], (
        "非回环来源没有被拒成 403")

    # D：先探再起、起后复探
    assert "_already_answering(" in mod_code, "没有「已经在跑就不重复启动」的判断"
    # 这一条必须数**调用**而不是数字符串出现次数：`def _already_answering(`
    # 也算一次匹配，于是把两处调用里的一处改成 `if False`，count 仍然 ≥2——
    # 变异测试实测漏过这一种（2026-11-11）。去掉定义行再数才是真的。
    call_sites = [l for l in mod_code.splitlines()
                  if "_already_answering(" in l and not l.lstrip().startswith("def ")]
    assert len(call_sites) >= 2, (
        "起之前与起之后都要探一次；只探一次的话「起来了但没答话」会漏报"
        "（当前调用点：%d 处）" % len(call_sites))
    assert re.search(r"started\s*:\s*bool", mod_code), (
        "结果里没有 started 这个字段：把 exit code 当「能用了」正是这一屏最容易撒的谎")
    assert re.search(r"reachable\s*:\s*bool", mod_code), "结果里没有 reachable 字段"
    assert "subprocess.Popen(" in mod_code, "没有真的执行命令的那一步（扫描口径变了？）"


def test_轻提示必须走全站_toast_而不是自造浮层():
    """模型中心那几个页面的「成功/失败一句话」必须派 app:toast，不许自己造浮层。

    2026-11-12：shared.js 里 alertNotify 原来是自建的 chip 浮层，
    position:fixed + z-index:40 + 2600ms 后 remove()。与 app.js:365 那套
    全站 toast 比，缺的东西每一处都有代价：

      · 没有语气分级——成功和失败长一个样；
      · 失败也自己消失——报错只活 2.6 秒，人还没读完；
      · 没有关闭按钮；
      · 不同文合并——批量失败一次弹五个一模一样的；
      · 不播报——读屏用户完全听不到「已保存」；
      · z-index 40 比 --z-pop(60)/--z-scrim(70) 都低，**弹窗开着时
        提示被压在遮罩下面**，人看不见还以为操作没反应。

    判据三段：
      A 函数体里派的是 app:toast 事件；
      B 不再自己 appendChild 一个带固定 z-index 的节点；
      C 失败类调用点带 'err' 语气（否则失败提示 4.2 秒后就没了）。
    """
    shared = code_lines((FRONTEND / "js" / "views" / "models" / "shared.js").read_text(encoding="utf-8"))
    assert "app:toast" in shared, "alertNotify 没有走全站 toast"
    assert re.search(r"export function alertNotify\(text, kind", shared), (
        "alertNotify 少了 kind 参数：失败提示没法标成 err，会被当成成功一样自动消失")
    # B：不许再有自造浮层
    assert "position:fixed;right:24px;bottom:24px" not in shared, (
        "alertNotify 又自己造浮层了：那样会绕过语气分级、读屏播报与层级")
    assert "setTimeout(() => el.remove(), 2600)" not in shared, (
        "又出现了固定 2600ms 自动移除：失败提示不该自己消失")

    # C：失败类调用点要标 err。只扫明确的失败措辞，避免误伤正常提示。
    fails = []
    for f in sorted((FRONTEND / "js" / "views").rglob("*.js")):
        for i, line in enumerate(code_lines(f.read_text(encoding="utf-8")).splitlines(), 1):
            if "alertNotify(" not in line:
                continue
            if not re.search(r"失败|不能为空|读不到|没跑成|不能空|没有可选", line):
                continue
            if "'err'" in line:
                continue
            fails.append(f"{f.relative_to(FRONTEND / 'js').as_posix()}:{i}")
    assert not fails, ("这些失败提示没标 'err'，会在 4.2 秒后自动消失，人读不完：\n  - "
                       + "\n  - ".join(fails))


def test_异步按钮必须显示进行中态():
    """点下去之后按钮要有「进行中」的可见反馈，不能只是变灰。

    2026-11-12 前端体验优化第二刀：全站 68 处 btn.disabled = true，
    改过文案的只有 2 处（models/engines.js 的启动服务）。其余 66 处点下去
    只是变灰——用户看不出「正在处理」还是「点坏了」，于是会再点一次；
    而按钮已经 disabled，第二次点击没有任何反应，体验上等于卡死。

    修法是把按钮交给 run() 管：await run('保存', fn, { btn }) 会走 withBusy，
    自动做完「禁用 + 换文案 + aria-busy + 结束后还原」，抛错也保证还原
    （否则一次网络抖动就把按钮永久废掉）。

    判据四段：
      A withBusy 做到改文案、aria-busy、finally 还原；
      B 有子元素的按钮不改文案（改了会把图标吃掉）；
      C run() 第三参能传 btn 且真的走 withBusy；
      D 视图里不再有「手写 disabled + run」的邻接形态。
    """
    util = code_lines((FRONTEND / 'js' / 'util.js').read_text(encoding='utf-8'))

    assert 'export async function withBusy(' in util, 'withBusy 不见了'
    start = util.index('export async function withBusy(')
    tail = util[start:]
    close = re.search(r'^}' + chr(36), tail, re.M)
    body = tail[:close.start()] if close else tail
    assert 'btn.textContent = doing' in body, '进行中没换文案'
    assert "btn.setAttribute('aria-busy', 'true')" in body, '没有给按钮标 aria-busy'
    assert 'finally' in body, '没有 finally：抛错时按钮会永久停在禁用态'
    assert 'btn.children.length' in body, (
        '没判子元素：带图标的按钮改 textContent 会把图标吃掉')

    assert re.search(r'export async function run\(label, fn, opts\)', util), (
        'run() 没有第三参 opts，调用点没法把按钮交进来')
    assert re.search(r'withBusy\(\s*busy', util), 'run() 收到 btn 却没走 withBusy'

    views = FRONTEND / 'js' / 'views'
    stragglers = []
    for f in sorted(views.rglob('*.js')):
        text = code_lines(f.read_text(encoding='utf-8'))
        for m in re.finditer(r'(\w+)\.disabled = true;\s*\n\s*(const \w+ = await run\()',
                             text):
            line = text[:m.start()].count(chr(10)) + 1
            stragglers.append(f.relative_to(views).as_posix() + ':' + str(line))
    assert not stragglers, (
        '这些地方还是手写「变灰 + run」，没传 { btn }，用户看不到进行中：'
        + chr(10) + '  - ' + (chr(10) + '  - ').join(stragglers))


def test_按钮进行中态必须真的传给了_run():
    """每条 run(...) 只要原先是手写禁用按钮的，就必须把按钮传进去。

    上一版按「全站总数 >= 15」兜底，被变异测试证伪：只把一个文件里的
    { btn } 全拆掉，总数仍然够 15，判据照样绿。改成**按文件**看：
    实测有这种形态的十个文件，每个都必须至少一处传了 btn。
    这样「某一个页面整批退化」一定会红，而不是被别的页面摊平。
    """
    views = FRONTEND / 'js' / 'views'
    SITES = ['review.js', 'system-users.js', 'asset-detail.js', 'asset-triage.js',
             'projects.js', 'shot-workbench.js', 'writing-documents.js', 'writing-editor.js',
             'writing-shots.js', 'writing-shot-editor.js', 'writing-draft.js', 'system-roles.js',
             'models/repo.js', 'models/engines.js']
    missing = []
    for name in SITES:
        text = code_lines((views / name).read_text(encoding='utf-8'))
        if not re.search(r'\{ btn:?\s', text):
            missing.append(name)
    assert not missing, (
        '这些页面一处都没把按钮交给 run()/withBusy，点下去不会显示进行中：'
        + chr(10) + '  - ' + (chr(10) + '  - ').join(missing))


def test_空状态必须给出下一步():
    """空状态不能只写「还没有」，得告诉人接下来做什么。

    2026-11-12 前端体验优化第三刀。实测全站 47 处空状态，其中 33 处只有
    一句话没有可点操作——最普遍的是「先选一个项目」出现 8 次。
    项目选择器其实就在顶栏，但空状态**没指过去**：人看到「先选一个项目」，
    第一反应是去找，而不是知道该点哪里。项目里已有正确范式
    （projects.js:304「右上角『新建项目』建第一个」，assets.js「去项目中心选」
    那颗按钮），只是没推广开。

    判据分两段：
      A 「先选一个项目」这类空状态必须带一条直达操作（按钮），
        不能只有文字；
      B 这个按钮必须真的绑了点击——画得出来点不动比不画更糟
        （结果窗那颗启动按钮就踩过这个坑）。
    """
    views = FRONTEND / 'js' / 'views'

    # A：这些视图在「没有项目」时必须给按钮，且 id 固定
    NEED = {'audio.js': 'audio-topick', 'review.js': 'review-topick',
            'composition.js': 'composition-topick', 'pipeline.js': 'pipeline-topick'}
    missing = []
    for name, btnid in NEED.items():
        text = code_lines((views / name).read_text(encoding='utf-8'))
        if ('id="' + btnid + '">') not in text:  # 精确到按钮元素，别看绑定那次出现
            missing.append(name)
    assert not missing, (
        '这些页面的「先选一个项目」空状态没有直达按钮，人得自己找侧栏：'
        + chr(10) + '  - ' + (chr(10) + '  - ').join(missing))

    # B：按钮要被绑上点击（同一个文件里出现 addEventListener + gotoEntry）
    unbound = []
    for name, btnid in NEED.items():
        text = code_lines((views / name).read_text(encoding='utf-8'))
        has_btn = re.search(r'id="' + btnid + r'"', text)
        has_bind = ('#' + btnid + "')?.addEventListener") in text
        if has_btn and not has_bind:
            unbound.append(name)
    assert not unbound, (
        '这些空状态按钮画出来了但没绑点击，点了没反应（比不画更糟）：'
        + chr(10) + '  - ' + (chr(10) + '  - ').join(unbound))


def test_数据标准核心代码集与Pydantic强类型落标():
    """核心数据元码值在 schemas.enums 中定义，且 Pydantic 模型使用强类型约束。

    对应《数据字典.md》§4.0.1 核心数据元码值标准目录：
    1. Literal 允许值与常量字典的 keys 完全对齐，不能多也不能少；
    2. ModelRegistrationIn / ValidationIn 等核心入参模型杜绝裸 str 回退。
    """
    import typing
    import models
    from schemas.model_center import ModelRegistrationIn
    from schemas.costs import ValidationIn

    # 1. 码值集合对齐
    assert set(typing.get_args(models.Capability)) == set(models.CAPABILITIES.keys())
    assert set(typing.get_args(models.DispatchMode)) == set(models.BACKENDS.keys())
    assert set(typing.get_args(models.HostingSource)) == set(models.REG_SOURCES.keys())
    assert set(typing.get_args(models.ValidationKind)) == set(models.VALIDATION_KINDS.keys())

    # 2. Pydantic 模型强类型落标守卫：字段类型注解不能是裸 str
    reg_annotations = ModelRegistrationIn.__annotations__
    assert reg_annotations["capability"] is models.Capability, "ModelRegistrationIn.capability 未使用 Capability 强类型"
    assert reg_annotations["backend"] is models.HostingSource, "ModelRegistrationIn.backend 未使用 HostingSource 强类型"

    val_annotations = ValidationIn.__annotations__
    assert val_annotations["capability"] is models.Capability, "ValidationIn.capability 未使用 Capability 强类型"
    assert val_annotations["backend"] is models.HostingSource, "ValidationIn.backend 未使用 HostingSource 强类型"
    assert val_annotations["kind"] is models.ValidationKind, "ValidationIn.kind 未使用 ValidationKind 强类型"




def test_适配器拆包门面完整且保持属性替换(monkeypatch):
    import adapters
    from adapters_pkg import core

    required = {
        "Param", "Price", "ModelSpec", "Adapter", "ADAPTERS", "MOCK_PARAMS",
        "MOCK_MODEL", "MANIFEST_VERSION", "MANIFEST_AXIS", "POLICY",
        "_INDEX", "_FASTMETAL", "_MLX_VIDEO", "_MFLUX", "_DRAW_THINGS",
        "_COMFYUI", "_OLLAMA", "_VOXCPM", "_ACE_STEP", "_DEEPSEEK",
        "_TEXT_CLOUD", "_WAN", "_VIDEO_CLOUD", "_CLOUD_OTHER", "_KEY_PREFIX_RE",
        "find", "effective_key_env", "resolved_key_env", "key_present",
        "key_fingerprint", "_preview_for_db", "_type_ok", "_check_one",
        "validate_params", "validate_mock_params", "health", "manifest_axis",
        "manifest_payload",
    }
    assert required <= set(adapters.__all__)
    assert all(hasattr(adapters, name) for name in required)
    assert adapters is core
    assert len((BACKEND / "adapters.py").read_text().splitlines()) < 20
    calls = []
    monkeypatch.setattr(adapters, "find", lambda *args: calls.append(args))
    adapters.effective_key_env("missing")
    assert len(calls) == 1


def test_执行器拆包门面与路径替换恢复(monkeypatch):
    import runners
    from runners_pkg import core, inputs

    required = {
        "RunnerUnavailable", "RunSpec", "build", "has_branch", "verify",
        "provider_receipt", "metrics_summary", "cleanup_partial",
        "_job_project_of", "_asset_project_of", "_resolve_input_image",
        "_comfyui_workflow_payload", "_fastmetal", "_mflux", "_cloud",
        "CLOUD_RUNNER", "ENGINE_HTTP_RUNNER", "LLM_RUNNER",
    }
    assert required <= set(runners.__all__)
    assert all(hasattr(runners, name) for name in required)
    assert runners is core
    assert len((BACKEND / "runners.py").read_text().splitlines()) < 60
    assert runners.CLOUD_RUNNER == BACKEND / "cloud_run.py"
    original = runners._job_project_of
    with monkeypatch.context() as patch:
        patch.setattr(runners, "_job_project_of", lambda job_id: 123)
        path = runners.JOBS_DIR.resolve() / "98765" / "outputs" / "image.png"
        assert runners._is_platform_artifact(path, {"id": 1, "project_id": 123})
        assert not runners._is_platform_artifact(path, {"id": 1, "project_id": 124})
        patch.delattr(runners, "_job_project_of")
        assert not hasattr(inputs, "_job_project_of")
    assert runners._job_project_of is inputs._job_project_of is original


def test_业务拆包门面与可变状态保持一致(monkeypatch):
    import asset_studio
    import production
    from asset_studio_pkg import images, prompts
    from production_pkg import stats

    for module, name, required in (
        (production, "production", {
            "project_overview", "project_stats", "episode_board", "next_tasks",
            "shot_workbench", "referencing_shots", "asset_impact", "STAGES",
            "_audio_wired", "_MACHINE_TOTAL_GB"}),
        (asset_studio, "asset_studio", {
            "submit_generation", "generation_view", "generation_summary",
            "build_text_prompt", "parse_sections", "create_variant", "update_variant",
            "import_generated_image", "import_generated_image_tx", "ImportUnusable"}),
    ):
        assert required <= set(module.__all__)
        assert all(hasattr(module, key) for key in required)
        assert len((BACKEND / f"{name}.py").read_text().splitlines()) < 70
    with monkeypatch.context() as patch:
        patch.setattr(production, "_MACHINE_TOTAL_GB", None)
        stats._MACHINE_TOTAL_GB = 17.5
        assert production._MACHINE_TOTAL_GB == 17.5
        production._MACHINE_TOTAL_GB = None
        assert stats._MACHINE_TOTAL_GB is None
        original = asset_studio.ImportUnusable
        patch.setattr(asset_studio, "ImportUnusable", ValueError)
        assert images.ImportUnusable is ValueError
        patch.delattr(asset_studio, "ImportUnusable")
        assert not hasattr(images, "ImportUnusable")
    assert asset_studio.ImportUnusable is images.ImportUnusable is original
    assert asset_studio.parse_sections is prompts.parse_sections


def test_作业服务拆包门面保留唯一提交与闸门替换(monkeypatch):
    import services
    import services.jobs as jobs
    from services.jobs_pkg import admission

    required = {
        "submit_job", "verify_job_links", "shot_source_version", "shot_asset_ids",
        "shot_variant_ids", "job_source_stale", "_service_engine_gate", "_cost_of",
        "concurrency_now", "set_concurrency", "worker_status", "job_detail_view",
        "retry_preview", "reconcile_job", "mark_job_attention", "JobMissing",
        "JobStateConflict",
    }
    assert required <= set(jobs.__all__)
    assert all(hasattr(jobs, name) for name in required)
    assert services.submit_job is jobs.submit_job is admission.submit_job
    assert len((BACKEND / "services/jobs.py").read_text().splitlines()) < 50
    original = jobs._service_engine_gate
    with monkeypatch.context() as patch:
        gate = lambda *args: None
        patch.setattr(jobs, "_service_engine_gate", gate)
        assert admission._service_engine_gate is gate
        patch.delattr(jobs, "_service_engine_gate")
        assert not hasattr(admission, "_service_engine_gate")
    assert jobs._service_engine_gate is admission._service_engine_gate is original


def test_宽泛异常只用于已审计的恢复边界():
    from collections import Counter

    allowed = {
        ("worker.py", "process"): 3,
        ("worker.py", "main"): 7,
        ("db.py", "get_conn"): 1,
        ("db.py", "transaction"): 1,
        ("migrate.py", "migrate"): 1,
        ("worker_daemon.py", "_loop"): 1,
        ("routers/users.py", "delete_user"): 2,
        ("agents_pkg/executor.py", "_execute"): 1,
        ("agents_pkg/executor.py", "_record_error"): 1,
        ("agents_pkg/executor.py", "tick"): 1,
        ("asset_studio_pkg/images.py", "import_generated_image"): 1,
        ("asset_studio_pkg/images.py", "import_generated_image_tx"): 1,
        ("asset_studio_pkg/batches.py", "tick"): 1,  # 单步故障隔离，失败落库后继续本轮其他步骤。
        ("pipeline_pkg/execute.py", "_run_internal_node"): 1,
        ("pipeline_pkg/dispatch.py", "_prefetch_export_probes"): 1,
        ("services/documents.py", "create_document"): 1,
    }
    found = Counter()
    for file in BACKEND.rglob("*.py"):
        if set(file.relative_to(BACKEND).parts) & {".venv", "tests", "data", "migrations", "__pycache__"}:
            continue
        tree = ast.parse(file.read_text())
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            broad = node.type is None or any(
                isinstance(item, ast.Name) and item.id in {"Exception", "BaseException"}
                for item in ast.walk(node.type))
            if not broad:
                continue
            parents = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
            name = min(parents, key=lambda f: f.end_lineno - f.lineno).name if parents else "<module>"
            found[(file.relative_to(BACKEND).as_posix(), name)] += 1
    assert found == allowed, f"宽泛捕获的恢复边界发生变化，请逐处审计其补偿或隔离职责：{found}"


def test_模型中心拆包保留符号与替换恢复(monkeypatch):
    import model_center
    from model_center_pkg import labels, scenes, probe
    required = {
        "BASE_TAG", "IMAGE_TAG", "UNINTEGRATED_ENGINES", "STATUS_LABEL",
        "_loads", "derived_tags", "producible_tags", "health_row", "_health_of",
        "verified_kinds", "_verification_index", "_kinds_of", "catalog", "item_for",
        "_tags_of", "_engine_only_row", "_base_spec_fields", "_registered_row",
        "_unregistered_row", "_manifest_axis", "find_adapter", "_find_adapter",
        "_orphan_row", "_slot_current_model", "_status_of", "_status_detail_of",
        "stats", "resolve_scene", "_resolve", "probe_all",
        "adapters", "engines", "model_center", "json", "Row",
    }
    assert required == set(model_center.__all__)
    assert all(hasattr(model_center, name) for name in required)
    assert len((BACKEND / "model_center.py").read_text().splitlines()) < 70
    original = model_center._loads
    with monkeypatch.context() as patch:
        patch.setattr(model_center, "_loads", lambda *_: ["回归标签"])
        assert model_center._tags_of("", {}, {}, set()) == [
            {"tag": "回归标签", "source": "manual", "verified": False}]
        patch.delattr(model_center, "_loads")
        assert not hasattr(labels, "_loads")
    assert model_center._loads is labels._loads is original
    original_catalog = model_center.catalog
    with monkeypatch.context() as patch:
        fake = lambda **_: []
        patch.setattr(model_center, "catalog", fake)
        assert scenes.catalog is probe.catalog is fake
    assert scenes.catalog is probe.catalog is model_center.catalog is original_catalog


def test_模型中心分域依赖无环且可独立导入():
    import graphlib
    import subprocess
    import sys
    package = BACKEND / "model_center_pkg"
    domains = {p.stem for p in package.glob("*.py")} - {"__init__", "core"}
    edges = {}
    for name in domains:
        tree = ast.parse((package / f"{name}.py").read_text())
        edges[name] = {n.module for n in ast.walk(tree)
                       if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module in domains}
        assert not any(isinstance(n, ast.Import) and any(a.name == "model_center" for a in n.names)
                       for n in ast.walk(tree)), "子域不能反向依赖兼容门面"
        result = subprocess.run([sys.executable, "-c", f"import model_center_pkg.{name}"],
                                cwd=BACKEND, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
    assert set(graphlib.TopologicalSorter(edges).static_order()) == domains


@pytest.mark.parametrize("context_name", ["get_conn", "transaction"])
def test_数据库回滚日志在写事务释放后记录(monkeypatch, context_name):
    import db
    from types import SimpleNamespace
    observations = []
    def warning(*args):
        assert not connection.in_transaction, "日志 I/O 不得占着 SQLite 写锁"
        observations.append(args)
    monkeypatch.setattr(db, "get_logger", lambda _: SimpleNamespace(warning=warning))
    with pytest.raises(RuntimeError, match="synthetic failure"):
        with getattr(db, context_name)() as connection:
            connection.execute("CREATE TEMP TABLE round3_rollback_probe (value INTEGER)")
            connection.execute("INSERT INTO round3_rollback_probe VALUES (1)")
            assert connection.in_transaction
            raise RuntimeError("synthetic failure")
    assert observations == [("operation_rollback error=%s", "RuntimeError")]


def test_迁移回滚完成后才记录日志(monkeypatch, tmp_path):
    import sqlite3
    import migrate as migration
    from types import SimpleNamespace
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    script = tmp_path / "9999_synthetic.sql"
    script.write_text("CREATE TABLE round3_probe (id INTEGER);\nINSERT INTO missing_table VALUES (1);\n")
    observations = []
    def warning(*args):
        assert not connection.in_transaction
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='round3_probe'").fetchone() is None
        observations.append(args)
    monkeypatch.setattr(migration, "_connect", lambda: connection)
    monkeypatch.setattr(migration, "_discover", lambda: [(9999, script)])
    monkeypatch.setattr(migration, "_backup", lambda *args, **kwargs: None)
    monkeypatch.setattr(migration, "get_logger", lambda _: SimpleNamespace(warning=warning))
    with pytest.raises(sqlite3.OperationalError):
        migration.migrate(verbose=False)
    assert observations == [("operation_rollback error=%s", "OperationalError")]


def test_夜间自绘下拉必须彻底隐藏原生select且具备防裁切基线():
    """防复发守卫（2026-11-26 macOS 夜间模式双影与文字裁切）：
    1. `.fv-pick>select.ctl` 必须带 `display:none !important`，避免视图高权重选择器
       （如 `.ad-ai-group select.ctl.xxx{display:block}`）把被接管的原生 <select> 翻出来叠层；
    2. `.fv-pick-btn` 全局基线须居中且不低于 32px，且 `pick.js` 抄写高度时有下限保护，
       避免 macOS 约 21px 的原生 <select> 高度压扁自绘按钮导致文字沉底裁切。
    """
    css = (FRONTEND / "css" / "app.css").read_text(encoding="utf-8")
    pick_js = (FRONTEND / "js" / "pick.js").read_text(encoding="utf-8")

    assert ".fv-pick>select.ctl{display:none !important}" in css, (
        "缺少 .fv-pick>select.ctl{display:none !important}，夜间模式原生 select 可能被视图样式翻出叠层"
    )
    m = re.search(r"^\.fv-pick-btn\{([^}]+)\}", css, re.M)
    assert m, "app.css 缺少 .fv-pick-btn 基线定义"
    btn_body = m.group(1)
    assert "display:flex" in btn_body and "align-items:center" in btn_body and "min-height:32px" in btn_body, (
        ".fv-pick-btn 缺少居中与 min-height:32px 防裁切基线"
    )
    assert "Math.max(rawH, 32)" in pick_js, (
        "pick.js 抄写原生 select 高度时缺少 32px 下限保护（macOS 原生 select 过矮会压扁按钮）"
    )



def test_force_password_encoded_paths(client):
    name = "gate_" + uuid.uuid4().hex[:10]
    password = "temporary-login"
    user_repo.create(name, name, hash_password(password), must_change_password=True, role_codes=["editor"])
    assert client.post("/api/auth/login", json={"username": name, "password": password}).status_code == 200
    assert client.get("/api/auth/%6de").json()["user"]["must_change_password"]
    for path in ("/api/%70rojects", "/api%2Fprojects", "/api/projects?next=/api/auth/me"):
        result = client.get(path)
        assert result.status_code == 403 and result.json()["detail"] == "请先修改初始口令"
    assert client.post("/api/auth/%70assword", json={
        "old_password": password, "new_password": "permanent-login"}).status_code == 200
    assert client.get("/api/%70rojects").status_code == 401
    assert client.post("/api/auth/login", json={"username": name, "password": "permanent-login"}).status_code == 200
    assert client.get("/api/%70rojects").status_code == 200


def test_rank_sql_matches_role_boundaries(people, fresh_project):
    from ranks import user_rank, row_rank
    from repositories.projects import projects

    pid = fresh_project("editor")
    owner = people["editor"]["id"]
    expected = {people[role]["id"]: rank for role, rank in
                (("viewer", 0), ("outsider", 0), ("admin", 1), ("superadmin", 2))}
    rows = {r["id"]: r for r in user_repo.list_all()}
    for uid, rank in expected.items():
        assert user_rank(rows[uid]) == row_rank(rows[uid]) == rank
    for rank in (0, 1, 2):
        for candidates in (projects.candidate_users(rank, owner), projects.member_candidates(pid, rank)):
            ids = {r["user_id"] for r in candidates}
            assert owner not in ids
            assert ids.intersection(expected) == {uid for uid, level in expected.items() if level <= rank}


def _direct_database_access(source: str) -> list[int]:
    tree = ast.parse(source)
    sqlite_names = {"sqlite3"}
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sqlite_names.update(alias.asname or alias.name for alias in node.names if alias.name == "sqlite3")
        if isinstance(node, ast.ImportFrom) and node.module in ("db", "sqlite3"):
            if any(alias.name in ("get_conn", "connect", "*") for alias in node.names):
                violations.append(node.lineno)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        owner = node.value.id if isinstance(node.value, ast.Name) else None
        # 智能体的工具分发入口与 SQLite 方法同名。
        if owner == "agent_tools" and node.attr == "execute":
            continue
        if node.attr in ("execute", "executemany", "executescript", "get_conn") or (
            node.attr == "connect" and owner in sqlite_names
        ):
            violations.append(node.lineno)
    return sorted(violations)


def test_request_and_runner_sql_stays_in_repositories():
    # 新包与顶层模块默认纳入。业务 SQL 统一归仓储。
    excluded = {"repositories", "tests", "data", "migrations", "__pycache__"}
    infrastructure = {"db.py", "backup.py", "migrate.py"}
    violations = []
    for entry in BACKEND.iterdir():
        if entry.name.startswith(".") or entry.name in excluded | infrastructure:
            continue
        for path in ([entry] if entry.is_file() else entry.rglob("*.py")):
            if path.suffix == ".py":
                for line in _direct_database_access(path.read_text(encoding="utf-8")):
                    violations.append((path.relative_to(BACKEND), line))
    assert not violations, violations


def test_database_guard_recognizes_aliases_and_tool_dispatch():
    assert _direct_database_access("""
import sqlite3 as sql
from db import get_conn as open_db
db.get_conn()
sql.connect(path)
write = cursor.execute
conn.executemany(query, values)
conn.executescript(script)
agent_tools.execute(code, args, ctx)
""") == [3, 4, 5, 6, 7, 8]


def test_writing_module_boundaries():
    """入口负责导航，视图单向依赖共享控件，禁止各自复制模型卡与参考选择器。"""
    from graphlib import TopologicalSorter

    views = FRONTEND / "js/views"
    modules = {f.name: f.read_text() for f in views.glob("writing*.js")}
    graph = {name: set(re.findall(r"""from ['"]\./(writing[^'"]*\.js)['"]""", source))
             for name, source in modules.items()}
    assert set(TopologicalSorter(graph).static_order()) == set(modules)
    assert {"writing-documents.js", "writing-shots.js"} <= graph["writing.js"]
    assert "querySelector(" not in modules["writing.js"]
    for action in ("rewrite", "draft", "extraction"):
        deps = graph[f"writing-{action}.js"]
        assert {"writing-model-picker.js", "writing-pricing.js"} <= deps
        if action != "extraction":
            assert "writing-context-picker.js" in deps
