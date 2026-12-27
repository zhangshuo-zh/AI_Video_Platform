
import log as _log
from workspace import PathError

import jobfiles
import json
import services
from services.artifact_state import load_artifact_states, media_index
from services.media_selection import input_media_path, matches_output

from repositories.documents import documents as docs
from repositories.compositions import compositions
from repositories.jobs import jobs as job_repo
from repositories.reviews import reviews





def _node_map(nodes) -> dict[str, dict]:
    return {row["node_key"]: dict(row) for row in nodes}



def _find_approval(node: dict, node_input: dict):
    """这一格等的是谁的签字。文档确认看文档那一档，产物审核看作业那一档。"""
    if node["node_type"] == "human_gate":
        doc_id = node_input.get("doc_id")
        if not doc_id:
            return None
        doc = docs.get(doc_id)
        if doc is None:
            return None
        try:
            current = services.read_content(doc)["version"]
        except (OSError, UnicodeError, PathError) as exc:
            _log.get_logger(__name__).debug("_find_approval_fallback error=%s", type(exc).__name__)
            return None
        signs = reviews.signs(reviews.DOCUMENT, doc_id, current)
    else:
        job_id = node_input.get("job_id") or node["job_id"]
        if not job_id:
            return None
        job = job_repo.get(job_id)
        if job is None:
            return None
        state = load_artifact_states([job], project_id=job["project_id"])[job["id"]]
        export = node["node_type"] == "export_review"
        sign = state.whole_sign if export else state.sign
        if sign is None or sign["decision"] not in ("approved", "rejected"):
            return None
        if sign["decision"] == "rejected":
            return dict(sign)
        if export:
            comp = compositions.by_job(job["id"])
            if not state.whole_approved or comp is None or not matches_output(state, comp):
                return None
        elif not state.approved:
            # 纯演练的 mock 节点可以验收文本报告。报告只推进演练，绝不作为媒体接力。
            if (job["provider_code"] == "mock" and sign["anchor"] == "artifact"
                    and all(item["exists"] and item["size"] > 0 for item in state.manifest)
                    and media_index(state.manifest, job["capability"]) is None):
                return dict(sign)
            return None
        return {**dict(sign), "binding": state.binding}
    # 同一版本可以有多条段落批注。只有整稿签字能决定整条产线的去向。
    for sign in signs:
        if sign["anchor"] == services.WHOLE_DOC_ANCHOR and sign["decision"] in ("approved", "rejected"):
            return dict(sign)
    return None




def _idempotency_key(run, node: dict) -> str:
    """确定性幂等键：同一条运行的同一个节点、同一次重试，键永远一样。

    这样即使有人绕过原子转态重放提交，`job.idempotency_key` 的 UNIQUE 也只会有
    一条作业——附件 §6.3 要的"不重复提交"由三层各自兜住，不靠其中任何一层单独成立。
    """
    return f"pl-{run['id']}-{node['node_key']}-a{int(node['retry_count'] or 0) + 1}"




def _review_binding(node) -> dict:
    """已签节点冻结签字及文件身份。旧节点至少应与原签字行相符。"""
    if not node["review_id"]:
        return {}
    try:
        output = json.loads(node["output_json"] or "{}")
    except (TypeError, ValueError):
        output = {}
    result = {"review_id": node["review_id"]}
    if isinstance(output, dict):
        for name in ("artifact_index", "artifact_version", "sha256", "review_anchor"):
            if name in output:
                result[name] = output[name]
    return result


def _upstream_source(node: dict, by_key: dict, capability: str) -> tuple[int | None, dict]:
    """遇到已审节点沿用当时签过的文件。没有审核节点才使用生成作业的当前选件。"""
    gate = "image_review" if capability == "image" else "shot_review"
    seen: set[str] = set()
    stack = _media_edges(node)
    while stack:
        key = stack.pop()
        if key in seen:
            continue
        seen.add(key)
        up = by_key.get(key)
        if not up:
            continue
        up_map = dict(up)
        if up_map.get("node_type") == gate and up_map.get("review_id"):
            try:
                job_id = json.loads(up_map["input_json"])["job_id"]
            except (KeyError, TypeError, ValueError):
                return None, _review_binding(up_map)
            return job_id, _review_binding(up_map)
        if up_map.get("node_type") == f"{capability}_generate" and up_map.get("job_id"):
            return int(up_map["job_id"]), {}
        stack += _media_edges(up)
    return None, {}


def _upstream_media(node: dict, by_key: dict, capability: str) -> str | None:
    jid, binding = _upstream_source(node, by_key, capability)
    if jid is None and not binding:
        return None
    job = job_repo.get(jid) if jid else None
    if job is None or job["status"] != "succeeded" or job["capability"] != capability:
        return ""
    return input_media_path(job, binding)


def _upstream_image(node: dict, by_key: dict) -> str | None:
    """关键帧使用经过边界校验的绝对路径。"""
    rel = _upstream_media(node, by_key, "image")
    target = jobfiles.resolve_artifact(rel) if rel else None
    return str(target) if target else None


def _upstream_video(node: dict, by_key: dict) -> str | None:
    """对口型节点使用镜头视频相对路径。"""
    return _upstream_media(node, by_key, "video") or None


def _deps_of(node) -> list[str]:
    try:
        return json.loads(node["depends_on_json"] or "[]")
    except ValueError:
        return []




def _shot_of_key(node_key: str) -> int | None:
    """`<模板key>#s<镜头id>` 里取出镜头 id；不是按镜头展开的节点返回 None。"""
    marker = "#s"
    if marker not in node_key:
        return None
    try:
        return int(node_key.rsplit(marker, 1)[1])
    except ValueError:
        return None




def _snapshot_of(run) -> dict:
    try:
        return json.loads(run["input_snapshot_json"] or "{}")
    except ValueError:
        return {}




def _media_edges(node) -> list[str]:
    """调度用全部依赖，取素材和审核对象时排除纯等待的跨镜边。"""
    sid = _shot_of_key(dict(node).get("node_key") or "")
    return [d for d in _deps_of(node) if sid is None or _shot_of_key(d) in (None, sid)]


def _upstream_job(node: dict, by_key: dict) -> int | None:
    """这个节点要认哪条作业：顺着依赖**逐层**往上找最近的一条。

    直接依赖常常是内部检查节点（`artifact_validate` 自己不挂 Job），
    只看一层就会找不到要审的作业。按层找（先看完这一层再上一层）保证拿到的是
    "离这一格最近的那条"；跨镜等待边没有媒体含义。
    """
    seen: set[str] = set()
    frontier = _media_edges(node)
    while frontier:
        nxt: list[str] = []
        for key in frontier:
            if key in seen:
                continue
            seen.add(key)
            up = by_key.get(key)
            if not up:
                continue
            up_job_id = dict(up).get("job_id")
            if up_job_id:
                return int(up_job_id)
            nxt += _media_edges(up)
        frontier = nxt
    return None
