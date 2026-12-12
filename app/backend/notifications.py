"""站内通知：谁该被告知、通知怎么落到人头上、已读怎么算（0049）。

这个模块只回答三件事，每件都有它必须这样的理由：

**1. 收件人是"指向"而不是"展开"**
`audience` 存成 `project:<id>`，查询时才解析成"当前的项目所有者 + 协作者"。
不展开成多行的理由：成员会变。展开的话，退出项目的人还留着他那份副本
（数据泄漏），新加入的人看不到历史（倒还算合理）。指向项目则两头都自然。

**2. 同一件事不重复打扰**
worker 掉线每 15 秒检查一次，若每轮发一条，几分钟就是几十条。
所以 `emit(..., dedupe_key=...)` 会先看"有没有一条同类未结的"，
有就不再发。**但"结清"要显式做**（`resolve`）——否则修好之后再掉一次
就发不出来了，那比重复更糟（真出事时没提醒）。

**3. 已读按人记**
一条通知可能被多个项目成员看到，各自标记已读互不影响。
所以 `notification_read` 是一张 (notification_id, user_id) 的表，
不是 notification 上的一个 `read_at` 列。
"""
from __future__ import annotations

import json
import sqlite3

from repositories import access_scope, notifications as notification_repo
from log import get_logger, sanitize_msg

logger = get_logger("fastvideo.notifications")

# 能出现在界面上的 kind。加新的要同时改 `js/notifications.js` 的图标映射，
# 否则会显示成一个没有图标的条目——不报错，但看着像坏了。
KINDS = ("worker_offline", "worker_daemon", "job_failed", "concurrency_risk")

LEVELS = ("info", "warn", "bad")

# 每种 kind 点进去该去哪一页。存的是**页面 id**（与 `modules.js` 一致），
# 不是完整 URL——端口和域名会变，路径不会。
DEFAULT_LINKS = {
    "worker_offline": ("models", {"sub": "运行监控"}),
    "worker_daemon": ("models", {"sub": "运行监控"}),
    "concurrency_risk": ("models", {"sub": "运行监控"}),
    "job_failed": ("generate", {}),
}


def emit(*, kind: str, title: str, body: str = "", level: str = "info",
         audience: str, dedupe_key: str = "",
         link_page: str = "", link_params: dict | None = None) -> int | None:
    """发一条通知。返回新通知的 id；因去重跳过时返回 None。

    `audience` 三选一：`user:<id>` / `project:<id>` / `config_admins`。
    拼错不会被静默忽略——格式不对直接抛，因为一条发错人的通知比没发更糟。
    """
    if kind not in KINDS:
        raise ValueError(f"不认识的 kind：{kind}（认的只有 {KINDS}）")
    if level not in LEVELS:
        raise ValueError(f"不认识的 level：{level}")
    if not _valid_audience(audience):
        raise ValueError(f"audience 格式不对：{audience!r}"
                         f"（应为 user:<id> / project:<id> / config_admins）")

    page, params = DEFAULT_LINKS.get(kind, ("", {}))
    if link_page:
        page = link_page
    if link_params is not None:
        params = link_params

    return notification_repo.insert(kind=kind, level=level, title=title, body=body, page=page,
                                    params=params, audience=audience, dedupe_key=dedupe_key)


def resolve(*, kind: str, audience: str, dedupe_key: str) -> int:
    """把同类未结通知标成"已解决"——删掉它们，让下一次真的能再发。

    为什么要删而不是加一个 resolved 列：这些是**过程性提醒**（worker 掉了），
    不是审计记录。留着会让人在"已恢复"之后还看到一堆过时的红条。
    真要审计，`config_change_log` 那一层才是干这个的。
    """
    return notification_repo.delete(kind=kind, audience=audience, dedupe_key=dedupe_key)


# 通知保留天数。为什么要有上限：这张表**只增不减**——`worker_daemon` 类
# 每次补起/失败各记一条，worker 每天崩 5 次就是 1825 条/年；而收件箱只取最近
# 30 条，留下的旧行既没人看、又让 COUNT(*) 未读越来越慢。
# 7 天与 `worker_node` 的 prune 同一个口径（lease.py 那条 DELETE），
# 运维上「一周前的通知还值不值得看」有一个统一答案。
NOTIFICATION_KEEP_DAYS = 7

# 上次清理的时间（monotonic 秒）。**不每轮都删**：`worker_node` 那条 prune
# 就是为同样的事被优化过（心跳 2 秒一次、每小时才清一遍），这里同一条道理——
# 清理要清的是"7 天前"，每 15 秒跑一遍永远是 0 行，等于拿写锁空转。
_last_prune = 0.0


def prune(force: bool = False) -> int:
    """删掉超过保留期的通知。返回删了几条。

    **已读表靠外键 CASCADE 跟着删**（0049 建表时写的 `ON DELETE CASCADE`），
    所以不用手动清 `notification_read`。
    """
    global _last_prune
    import time
    now = time.monotonic()
    if not force and now - _last_prune < 3600:
        return 0
    _last_prune = now
    try:
        return notification_repo.prune(NOTIFICATION_KEEP_DAYS)
    except sqlite3.Error as exc:
        logger.debug("notification_prune_skip err=%s", sanitize_msg(exc))
        return 0


def _valid_audience(audience: str) -> bool:
    if audience == "config_admins":
        return True
    for prefix in ("user:", "project:"):
        if audience.startswith(prefix):
            rest = audience[len(prefix):]
            return rest.isdigit() and int(rest) > 0
    return False


def _user_id(user) -> int:
    """从 `user` 里取 id。**deps.require_user 返回的是 sqlite3.Row**，不是 dict——
    用 `isinstance(user, dict)` 判会在真实请求里全部落空（收件箱永远是空），
    而单测里传 dict 又是好的。两种都认，才不会出现"测试绿、界面空"。
    """
    if user is None:
        return 0
    try:
        value = user["id"]
    except (KeyError, IndexError, TypeError):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def inbox(user, *, limit: int = 30, unread_only: bool = False) -> dict:
    """这个人该看的通知 + 未读数。

    `user` 是 `deps.require_user` 给的那一份 dict；`is_superuser` 或
    `system:config` 决定他能不能看到 `config_admins` 那类。
    """
    uid = _user_id(user)
    if not uid:
        return {"items": [], "unread": 0}
    limit = max(1, min(int(limit), 100))

    rows, unread = notification_repo.list_visible(uid, _my_project_ids(uid), _is_config_admin(user), limit, unread_only)

    items = []
    for row in rows:
        try:
            link_params = json.loads(row["link_params"] or "{}")
        except ValueError:
            link_params = {}
        items.append({
            "id": row["id"], "kind": row["kind"], "level": row["level"],
            "title": row["title"], "body": row["body"],
            "link_page": row["link_page"],
            "link_params": link_params if isinstance(link_params, dict) else {},
            "created_at": row["created_at"], "read": bool(row["is_read"]),
        })
    return {"items": items, "unread": int(unread)}


def _my_project_ids(uid: int) -> list[int]:
    """返回用户拥有或参与的项目 ID。管理员通知由独立的可见范围控制。"""
    try:
        return sorted(access_scope.user_project_ids(uid))
    except sqlite3.Error as exc:
        logger.warning("notification_projects_query_failed err=%s", sanitize_msg(exc))
        return []


def _is_config_admin(user) -> bool:
    """能不能看 `config_admins` 那类通知。判据与路由的 require_permission
    同一套：超管直接过，否则查 role_permission。"""
    try:
        if user["is_superuser"]:
            return True
    except (KeyError, IndexError, TypeError):
        pass
    try:
        # 项目里**没有** `has_permission` 这个函数（只有 `is_manager` 与
        # 路由层的 `require_permission`）。system:config 的实际人群就是
        # 管理员及以上——`models.js:140` 那几个页面挂的也是它。
        # 所以直接复用 `is_manager`，不另造一套判定。
        from access import is_manager
        return bool(is_manager(user))
    except (sqlite3.Error, KeyError, TypeError) as exc:
        logger.debug("notification_admin_check_fallback err=%s", sanitize_msg(exc))
        return False


def mark_read(user, notification_ids: list[int]) -> int:
    """把若干条标记为已读。返回真的新标了几条（重复标不算）。

    **只能标自己看得见的那几条**（2026-11-10 复核修的真空洞）。
    原来的实现拿到 id 就直接 `INSERT INTO notification_read`，不校验可见性——
    于是任何人 `POST /api/notifications/read {"ids":[1,2,3,...]}` 顺着 id 遍历
    就能把**全站**通知标成已读（包括别人的项目、管理员类的）。

    后果最阴的一种：用户 A 现在看不到"项目 5 掉线"（他还不是成员），
    却把它标成了已读；等他后来加入项目 5，那条通知带着"已读"出现，
    未读数不增加——**他永远不知道自己错过了什么**。

    修法：只对"当前可见"的 id 落库。判据就是 `仓储的可见范围筛选`——
    与 `inbox` / `mark_all_read` 同一份，三处口径必须一致。
    不可见的 id 静默跳过（不回错）：前端可能拿一份稍旧的列表来标，
    那时退回 403 会让整个"点开即已读"链路断掉，而跳过它没有副作用。
    """
    uid = _user_id(user)
    if not uid:
        return 0
    ids = [int(i) for i in (notification_ids or []) if str(i).isdigit()]
    if not ids:
        return 0
    return notification_repo.mark_visible(uid, _my_project_ids(uid), _is_config_admin(user), ids)


def mark_all_read(user) -> int:
    """把这个人当前看得见的未读**全部**标已读。返回标了几条。

    **不能用 `inbox(limit=100)` 取列表再标**（原来的写法，真缺陷）：
    `inbox` 的 `limit` 被钳在 100，所以未读超过 100 条时只标掉前 100 条，
    剩下的一直留着——而界面上这个按钮叫「全部已读」，点完角标还在，
    人会以为按钮坏了。实测：150 条未读 → 标掉 100 → 还剩 50。

    改成一条 `INSERT ... SELECT` 直接落库：
      * 可见范围复用与 `inbox` 完全相同的 `仓储的可见范围筛选()`，
        两边口径必须一致，否则会出现"角标显示 3、点全部已读还剩 2"。
      * `INSERT OR IGNORE` 让已读的跳过，`rowcount` 就是新增的条数。
      * 不设上限——"全部"就该是全部。
    """
    uid = _user_id(user)
    if not uid:
        return 0
    return notification_repo.mark_visible(uid, _my_project_ids(uid), _is_config_admin(user))
