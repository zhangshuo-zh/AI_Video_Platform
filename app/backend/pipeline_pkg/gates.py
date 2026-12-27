from models import JOB_STATUSES
from repositories.jobs import jobs as job_repo, retry_reason
from repositories.pipeline import NODE_FAILED, pipeline_repo

from .constants import JOB_NODES, NODE_STATUS_LABELS
from .graph import _snapshot_of




# 可重试作业的状态集合由 repositories.jobs 统一定义，上面直接 import 进来：
# 外部引用 `pipeline.RETRYABLE_JOB_STATUSES` 拿到的仍是同一个元组。


def reopen_conflict(run) -> str:
    """整条历史运行共用一个判据，写入时在事务内再查一次。"""
    if run["finished_at"] and not run["cancelled"]:
        busy = pipeline_repo.unfinished_for_episode(run["project_id"], run["episode_id"])
        if busy is not None:
            return f"这一集已有未结束的运行（#{busy['id']}），无法重开旧运行"
    return ""


def retry_gate(node, run, job=None, *, conflict=None, nodes=None) -> str:
    """这一格现在能不能重试。空串＝可以；否则返回给人看的那句原话。

    **一处判定，两处用**：`retry_node` 拿它决定抛不抛 409，`node_view` 拿它决定
    界面上那枚「重试这一格」摆不摆。原来界面自己按 `status === 'failed'` 判，
    而被驳回的审核节点（`error_code == 'review_rejected'`，服务端一律拒）在页面上
    就永远挂着一颗点了必然报错的钮——按钮该不该在，是业务规则，不是前端样式。

    `job` 传进来是为了让详情页一次批量取回作业后不再逐格回库；不传就按 `node["job_id"]`
    自己读一次（单格重试那条路只有一条作业，不值得为它多写一层）。
    """
    if run["cancelled"]:
        return "这条运行已经取消；重新起一条运行"
    if node["status"] != NODE_FAILED:
        return ("只有失败的节点能重试；这一格现在是"
                f"「{NODE_STATUS_LABELS.get(node['status'], node['status'])}」")
    if node["error_code"] == "review_rejected":
        return "审核已驳回。先查看审核意见并修订输入，结束当前运行后重新编排。"
    if node["error_code"] == "document_missing":
        # 读稿节点能重新读正文，但后续人工确认只认启动时绑定的文稿。
        needs_sign = node["node_type"] == "human_gate"
        if node["node_type"] == "document_input" and not (_snapshot_of(run).get("document") or {}).get("id"):
            if nodes is None:
                nodes = pipeline_repo.nodes_for_run(run["id"])
            needs_sign = any(n["node_type"] == "human_gate" for n in nodes)
        if needs_sign:
            return "本次运行启动时没有正文，无法补签。请先补剧本或小说，再重新编排。"
    if node["node_type"] in JOB_NODES and node["job_id"]:
        if job is None:
            job = job_repo.get(node["job_id"])
        if job is None:
            return "关联的作业已经不在了，没法重试"
        reason = retry_reason(job)
        if reason:
            return (f"作业 #{job['id']} 现在是「{JOB_STATUSES.get(job['status'], job['status'])}」，"
                    f"只有失败、已取消或待核对的作业能重试；{reason}")
    return reopen_conflict(run) if conflict is None else conflict
