"""项目中心按批读取。复用工作台交付与九阶段算法，不读取逐镜详情、费用或本机性能。"""
import sqlite3

from access import is_manager
from log import get_logger
from repositories.content import episodes
from repositories.jobs_parts.recovery import project_recovery
from repositories.projects import projects
from schemas.projects import ProjectCard

from .audio import _audio_wired
from .board import production_boards
from .delivery import episode_deliveries
from .state import DOING, FAILED, STAGES

_LABEL = {s["key"]: s["label"] for s in STAGES}
_log = get_logger(__name__)


def focus_stage(stages: list[dict], deliveries: dict[int, dict]) -> tuple[str | None, dict[str, int]]:
    """目标版已签的集不再催签。优先处理失效、退回和已合成待签，再检查制作缺口。"""
    if not stages:
        return None, {}
    open_ids = {eid for eid, delivery in deliveries.items() if not delivery["delivered"]}
    if not open_ids:
        return "deliver", {}
    rows = {s["key"]: [r for r in s["per_episode"] if r["episode_id"] in open_ids] for s in stages}
    issues = {
        "compose": sum(r["failed"] for r in rows["compose"]),
        "deliver": sum(bool(deliveries[eid].get("returned")) for eid in open_ids),
        "video": sum(r["failed"] for r in rows["video"]),
        "audio": sum(r["failed"] for r in rows["audio"]),
        "parse": sum(r["status"] == FAILED for r in rows["parse"]),
        "assets": sum(bool(r["blocked"]) for r in rows["assets"]),
    }
    issues = {key: n for key, n in issues.items() if n}
    if issues:
        return next(iter(issues)), issues
    if any(r["done"] for r in rows["compose"]):
        return "deliver", {}
    if any(r["status"] == DOING for r in rows["compose"]):
        return "compose", {}
    if any(r["pending"] for r in rows["review"]):
        return "review", {}
    if any(r["pending"] or r["status"] == DOING for r in rows["parse"]):
        return "parse", {}
    # 允许直接建立分镜，未导入原稿或未启动解析不阻断已经开始的制作。
    for key in ("assets", "storyboard", "video", "audio"):
        if any(r["done"] < r["total"] for r in rows[key]):
            return key, {}
    if any(not r["total"] for r in rows["storyboard"]):
        return ("storyboard" if any(r["done"] for r in rows["script"]) else "script"), {}
    return "compose", {}


def read_cards(ids: list[int], user, read_jobs: bool) -> list[ProjectCard]:
    active = projects.active_subset(ids, user["id"], is_manager(user))
    if not active:
        return []
    recoveries = project_recovery(active) if read_jobs else {}
    wired = _audio_wired()
    result = []
    for pid in active:
        try:
            eps = episodes.list_by_project(pid)
            deliveries = episode_deliveries(pid, with_evidence=False)
            _, stages = production_boards(pid, eps, deliveries, None, False,
                                          project_scope=True, audio_wired=wired)
            if set(deliveries) != {e["id"] for e in eps}:
                continue  # 分集列表在两次读取之间发生变化，客户端可单独刷新
            focus, issues = focus_stage(stages, deliveries)
            index = {s["key"]: s for s in stages}
            stage = index[focus] if focus else {}
            result.append(ProjectCard(
                project_id=pid, episodes=len(eps), delivered=index.get("deliver", {}).get("done", 0),
                focus=focus, label=_LABEL[focus] if focus else "尚未建集",
                done=stage.get("done", 0), total=stage.get("total", 0),
                recovery=recoveries.get(pid), issues=issues))
        except (sqlite3.Error, OSError, ValueError) as exc:
            _log.warning("project_card_unavailable project=%s error=%s", pid, type(exc).__name__)
    return result
