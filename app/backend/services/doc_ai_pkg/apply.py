"""确认写回与版本冲突处理。"""
import docai
from config import LOCK_MINUTES
from ..documents import create_document, read_content, save_content
from ..errors import Conflict
from .preview import _ai_job_for_doc, _ai_result_text


def apply_doc_ai(doc, job_id: int, actor: str, user_id: int, *,
                 mode: str = "inplace", title: str = "") -> dict:
    """把成功的 AI 结果写回正文（原地保存或另存为新剧本）。写盘、锁、冲突、Git 全部复用 documents 服务。"""
    job, ref = _ai_job_for_doc(doc, job_id)
    if job["status"] != "succeeded":
        raise docai.DocAiInvalid("AI 作业没有成功结束，不能应用")
    if mode == "save_as_script":
        if ref["operation"] != "scriptify":
            raise docai.DocAiInvalid("只有「剧本化」结果支持另存为新剧本")
        result = _ai_result_text(job)
        if not result.strip():
            raise docai.DocAiInvalid("AI 返回了空结果，不能另存")
        new_title = (title or "").strip()[:80] or f"{doc['title']}（剧本）"[:80]
        created = create_document(
            doc["project_id"], doc["episode_id"], "script",
            new_title, result.strip(), actor,
            commit_message=f"AI 剧本化另存：{new_title}（源于《{doc['title']}》作业 #{job['id']}）",
        )
        return {
            "job": job, "ref": ref,
            "saved": {
                "row": created["row"],
                "version": created["version"],
                "commit": created["commit"],
                "changed": True,
            },
            "apply_target": "save_as_script",
            "created": created["row"],
        }
    if mode != "inplace":
        raise docai.DocAiInvalid(f"不支持的应用模式：{mode}")
    base = read_content(doc)
    if base["version"] != ref["base_version"]:
        raise Conflict(
            "文档在 AI 运行期间被改过（版本已变），这次结果不能应用。"
            "原文保持不动；需要的话重新跑一次。", base["version"])
    result = _ai_result_text(job)
    applied = docai.apply_text(base["content"], result,
                               ref.get("apply_mode", "replace_document"),
                               int(ref.get("selection_start") or 0),
                               int(ref.get("selection_end") or 0))
    label = ref.get("operation_label") or docai.operation_label(ref["operation"])
    saved = save_content(
        doc, applied, base["version"], actor, user_id, LOCK_MINUTES,
        commit_message=f"AI {label}：{doc['title']}（作业 #{job['id']}）")
    return {"job": job, "ref": ref, "saved": saved, "apply_target": "inplace"}
