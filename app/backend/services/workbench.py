
from log import get_logger as _get_logger
from workspace import PathError

import access
import jobfiles

from repositories.documents import documents as docs
from repositories.jobs import jobs
from repositories.projects import projects as project_repo
from repositories.reviews import reviews
from repositories.workbench import workbench as workbench_repo

from .artifact_review import artifact_version_of_manifest
from .documents import read_content
from .errors import ARTIFACT_ANCHOR, WHOLE_DOC_ANCHOR

_audit_log = _get_logger(__name__)


# ---------- 首页工作台：跨模块待办聚合 ----------

# 产物待签只看最近这一批可审作业：与审核中心产物队列同一个窗口
# （`reviews.job_queue` 的 limit 也是 200）。数字是"这 200 条里还剩几条没签"，
# 不是全库历史欠账——全量扫会把首页拖慢，而且几年前的作业也不该算进"今天该干什么"。
WORKBENCH_ARTIFACT_WINDOW = 200




def _pending_documents_for(project_ids: list[int]) -> dict[int, int]:
    """一组项目各自的"还没整篇签过的文档数"，三趟批量读完。

    判据与 `_pending_documents` 一字不差：版本令牌现算（`read_content`），
    读不到正文的不算待办。这里只解决**怎么读**——首页列的是全部在产项目，
    逐项目回库在规模基准里量到 25 个项目 159 次、8 个项目 57 次，是随项目数长的。
    """
    if not project_ids:
        return {}
    out = {int(pid): 0 for pid in project_ids}
    rows = docs.list_by_projects(project_ids)
    signs_by_doc = reviews.signs_by_targets(reviews.DOCUMENT,
                                            [int(r["id"]) for r in rows])
    for doc in rows:
        try:
            version = read_content(doc)["version"]
        except (OSError, UnicodeError, PathError) as exc:
            _audit_log.debug("_pending_documents_for_fallback error=%s", type(exc).__name__)
            continue
        signed = any(s["anchor"] == WHOLE_DOC_ANCHOR and s["base_version"] == version
                     for s in signs_by_doc.get(int(doc["id"]), []))
        if not signed:
            out[int(doc["project_id"])] = out.get(int(doc["project_id"]), 0) + 1
    return out




def _manifest_versions(paths: dict[int, str], cache: dict[int, str]) -> None:
    """一次工作台请求内复用清单，同一条作业只查盘一次。"""
    missing = [key for key in paths if key not in cache]
    if missing:
        manifests = jobfiles.artifacts_many([paths[key] for key in missing])
        for key, manifest in zip(missing, manifests, strict=True):
            cache[key] = artifact_version_of_manifest(manifest)


def _pending_artifacts_for(project_ids: list[int], cache: dict[int, str] | None = None) -> dict[int, int]:
    """没有整条签字即待审，签过的还需查盘验证是否仍为当前版本。"""
    if not project_ids:
        return {}
    versions = cache if cache is not None else {}
    counts = dict.fromkeys(project_ids, 0)
    owners = {}
    paths = {}
    signs: dict[int, set[str]] = {}
    for row in reviews.artifact_window(project_ids, ARTIFACT_ANCHOR, WORKBENCH_ARTIFACT_WINDOW):
        key = row["job_id"]
        owners[key] = row["project_id"]
        if row["base_version"] is not None:
            paths[key] = row["result_paths_json"]
            signs.setdefault(key, set()).add(row["base_version"])
    _manifest_versions(paths, versions)
    for key, pid in owners.items():
        if key not in signs or versions[key] not in signs[key]:
            counts[pid] += 1
    return counts


def _signed_ready_for(project_ids: list[int], cache: dict[int, str] | None = None) -> dict[int, int]:
    """与手动合成共用最新成功视频。任一锚点通过且版本相符，签字后尚未出成片。"""
    versions = cache if cache is not None else {}
    candidates = workbench_repo.signed_ready_candidates(project_ids)
    if not candidates:
        return {}
    approved: dict[int, set[str]] = {}
    for row in candidates:
        approved.setdefault(row["job_id"], set()).add(row["base_version"])
    latest = jobs.latest_succeeded_videos_by_episodes(
        list({row["episode_id"] for row in candidates}), review_only=True)
    signed = [row for row in latest.values() if row["id"] in approved]
    _manifest_versions({row["id"]: row["result_paths_json"] for row in signed}, versions)
    counts: dict[int, int] = {}
    for row in signed:
        if versions[row["id"]] in approved[row["id"]]:
            pid = row["project_id"]
            counts[pid] = counts.get(pid, 0) + 1
    return counts


def _throughput_for(project_ids: list[int]) -> dict:
    """本机出片速度：单镜视频耗时、每分钟能出多少秒成片。

    只统计**已成功且有机时**的作业；排队与重试不算进来（它们不是产线速度）。
    `shot_sec` 用的是镜头设定时长——成片实际时长要看 `composition.duration_ms`，
    但那个只对出过成片的集有值，做不出"单镜"口径，所以这里标明折算方式。
    """
    caliber = "仅统计本机首轮成功的镜头视频与图像生成；按镜头设定时长折算产能"
    empty = {"samples": 0, "video_avg_sec": None, "image_avg_sec": None,
             "per_minute_sec": None,
             "caliber": caliber}
    if not project_ids:
        return empty
    rows = workbench_repo.throughput_rows(project_ids)
    agg = {r["capability"]: dict(r) for r in rows}
    video = agg.get("video") or {}
    image = agg.get("image") or {}
    samples = sum(int(r["n"]) for r in rows)
    if not samples:
        return empty
    per_minute = None
    if video.get("total_ms") and video.get("shot_sec"):
        per_minute = round(60 * float(video["shot_sec"]) / (float(video["total_ms"]) / 1000), 1)
    return {
        "samples": samples,
        "video_avg_sec": (round(float(video["total_ms"]) / int(video["n"]) / 1000, 1)
                          if video.get("total_ms") else None),
        "image_avg_sec": (round(float(image["total_ms"]) / int(image["n"]) / 1000, 1)
                          if image.get("total_ms") else None),
        "per_minute_sec": per_minute,
        "caliber": caliber,
    }




def _pending_documents(project_id: int) -> int:
    """当前正文版本上还没整篇签字的文档数。

    版本令牌用 `read_content` 现算，和审核中心同一处定义——不在库里另存一份
    正文哈希，否则"文件被手改过、库没跟上"就成了两套事实。
    读不到正文（文件被人手工删了）不算待办：宁可少报一条，
    也不拿一个点进去就 404 的数字催人。
    """
    return _pending_documents_for([project_id]).get(int(project_id), 0)




def _pending_artifacts(project_id: int) -> int:
    """最近这批可审作业里，当前产物清单上还没整条签字的条数。

    产物摘要（`artifact_version`）每次现算：文件被清理或被顶掉，摘要就变，
    旧签字自然不算数——首页不会把"产物早就没了、页面上还挂着通过"算成已签。
    """
    return _pending_artifacts_for([project_id]).get(int(project_id), 0)




def workbench(user) -> dict:
    """首页工作台：按"我看得见的在产项目"聚合待办。只读，不写任何状态。

    每个数字只有一个定义处：
    - `review_documents`／`review_artifacts`：见上面两个函数（版本对不上就不算签过）；
    - `jobs_failed`／`needs_attention`：`job.status` 原值，不做窗口裁剪；
    - `runs_active`：还没收尾、也没被取消的产线运行。
    归档项目不计：归档的意思是"先不挡在眼前"，它不该出现在待办里。
    """
    rows = project_repo.list_visible(user["id"], access.is_manager(user), "active")
    project_ids = [int(r["id"]) for r in rows]
    status_counts = workbench_repo.job_status_counts(project_ids)
    run_counts = workbench_repo.active_run_counts(project_ids)
    pending_docs = _pending_documents_for(project_ids)
    versions: dict[int, str] = {}
    pending_arts = _pending_artifacts_for(project_ids, versions)
    signed_ready = _signed_ready_for(project_ids, versions)
    projects = []
    for row in rows:
        pid = int(row["id"])
        by_status = status_counts.get(pid, {})
        projects.append({
            "id": pid, "name": row["name"],
            "review_documents": pending_docs.get(pid, 0),
            "review_artifacts": pending_arts.get(pid, 0),
            "jobs_failed": by_status.get("failed", 0),
            "needs_attention": by_status.get("needs_attention", 0),
            "runs_active": run_counts.get(pid, 0),
            "signed_ready": signed_ready.get(pid, 0),
        })
    keys = ("review_documents", "review_artifacts", "jobs_failed",
            "needs_attention", "runs_active", "signed_ready")
    return {
        "counts": {key: sum(p[key] for p in projects) for key in keys},
        "projects": projects,
        "artifact_window": WORKBENCH_ARTIFACT_WINDOW,
        # 产能读数与待办同一个接口给：首页只拉一次，不会出现"待办说 12 条、
        # 产能说 3 条样本"这种两个时刻的口径。
        "throughput": _throughput_for(project_ids),
    }
