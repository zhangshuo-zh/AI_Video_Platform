"""worker 掉线的告警：找出被影响的项目、通知对的人、恢复后结清（0049）。

这一层要解决的问题是需求原话那句：「如果 worker 停止、掉线影响任务运行，
被影响的项目所属的用户和协作用户可以收到消息提醒，点击跳转至相关页面处理」。

拆开是三件事，每件都有一个不能想当然的地方：

**1. 「被影响」怎么判**
不是"所有项目"，也不是"所有有作业的项目"——是**还有活没干完**的项目。
判据只看排队里那批：`status = 'queued'` 的作业所属项目。
跑完的、失败的都不算（那些用户已经知道了，再提醒就是噪音）。

**2. 通知谁**
`audience='project:<id>'`，由 `notifications.inbox()` 在查询期解析成
"当前项目所有者 + 协作者"。**不在发的时候展开成员名单**——成员会变，
而且退出的成员不该留着副本。

**3. 恢复后要结清**
worker 回来之后，那条"掉线"通知就过时了。不结清的话：
`dedupe_key` 会把下次真的掉线挡住（见 `notifications.emit` 的去重），
于是真出事时反而没提醒——比重复提醒糟得多。
"""
from __future__ import annotations

from log import get_logger as _get_logger
import sqlite3

from repositories import notifications as notification_repo
from repositories.jobs_parts import observations

_audit_log = _get_logger(__name__)

# 与 `worker_supervisor` 的判活同一套口径，但这里只看"有没有人在跑"，
# 不重复探 pid——调用方已经探过了。
DEDUPE_PREFIX = "worker_offline"


def queued_by_project() -> dict[int, int]:
    """还排着的作业按项目分组：`{project_id: 条数}`。

    只数 `queued`：`starting/running` 说明 worker 正好在跑它，
    这时候掉线确实是"被打断"，但那条由 `recover_stale` 收成 failed，
    走的是"作业失败"那条通知，不是"队列停了"这条。
    """
    try:
        return observations.queued_by_project()
    except (sqlite3.Error, TypeError, ValueError) as exc:
        _audit_log.debug("queued_by_project_fallback error=%s", type(exc).__name__)
        return {}


def notify_offline(*, online: int, queued_total: int) -> list[int]:
    """worker 掉线时通知受影响的项目。返回真的发出去了的几个 project_id。

    `online == 0 and queued_total > 0` 才发——有 worker 在跑就不算"队列停了"，
    队列空则没人被影响（不必打扰）。这两条前置判断是"不制造噪音"的关键。
    """
    if online > 0:
        return []
    # 即便其他项目仍在等，已排空的项目也应立即退出本次事件。仓储直接复查队列。
    resolve_offline(online=False)
    if queued_total <= 0:
        return []
    import notifications

    sent: list[int] = []
    for project_id, count in queued_by_project().items():
        nid = notifications.emit(
            kind="worker_offline",
            level="bad",
            title=f"项目 #{project_id} 的 Worker 离线",
            body=f"首次发现时有 {count} 条作业等待领取。请有权限的成员检查运行监控。",
            audience=f"project:{project_id}",
            # 同项目同一轮掉线只留一条；`resolve_offline` 在恢复时清掉，
            # 这样"再掉一次"还能发出来。
            dedupe_key=f"{DEDUPE_PREFIX}:{project_id}",
            link_page="models",
            link_params={"sub": "运行监控"},
        )
        if nid:
            sent.append(project_id)
    return sent


def resolve_offline(*, online: bool = True) -> int:
    """上线结束全部对应队列事件，离线期间只结清已排空项目。"""
    try:
        return notification_repo.clear_queue_notices(
            kind="worker_offline", prefix=DEDUPE_PREFIX, online=online)
    except (sqlite3.Error, TypeError, ValueError) as exc:
        _audit_log.debug("resolve_offline_fallback error=%s", type(exc).__name__)
        return 0
