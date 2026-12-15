"""作业归属、结果解析及预览。"""
import docai
import jobfiles
import json
from config import DOC_MAX_BYTES
from models import JOB_STATUSES
from repositories.jobs import jobs as job_repo
from ..documents import read_content
from ..errors import DocAiJobMissing


def _project_draft_preview_base(job) -> dict:
    return {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "error_message": job["error_message"],
        "ready": False, "title": "", "alt_titles": [], "summary": "",
        "content": "", "outro": "", "raw_text": "", "note": "",
    }


def project_draft_preview(project_id: int, job_id: int) -> dict:
    """读取项目级起草作业状态；成功后解析结构化预览，不写任何文档。"""
    job = job_repo.get(job_id)
    if job is None:
        raise DocAiJobMissing("AI 作业不存在")
    try:
        refs = json.loads(job["input_refs_json"] or "[]")
    except (ValueError, TypeError):
        refs = []
    ref = (refs[0] if isinstance(refs, list) and refs
           and isinstance(refs[0], dict) else None)
    if (job["project_id"] != project_id or ref is None
            or ref.get("project_draft") is not True):
        raise DocAiJobMissing("AI 作业不存在")
    out = _project_draft_preview_base(job)
    if job["status"] != "succeeded":
        if job["status"] == "failed":
            out["note"] = "起草作业失败，未生成可预览的内容。"
        else:
            out["note"] = "作业还没有成功结束；预览尚未生成。"
        return out
    try:
        raw = _ai_result_text(job)
    except docai.DocAiInvalid as exc:
        out["note"] = str(exc)
        return out
    parsed = docai.parse_project_draft_output(raw)
    out.update({
        **parsed,
        "ready": True,
        "raw_text": raw,
        "note": "预览已生成，尚未保存为文档；保存前不会新增文档记录。",
    })
    return out


def project_summary_preview(project_id: int, job_id: int) -> dict:
    """读取故事简介提炼作业状态；成功后清洗并返回纯文本简介。"""
    job = job_repo.get(job_id)
    if job is None:
        raise DocAiJobMissing("AI 作业不存在")
    try:
        refs = json.loads(job["input_refs_json"] or "[]")
    except (ValueError, TypeError):
        refs = []
    ref = (refs[0] if isinstance(refs, list) and refs
           and isinstance(refs[0], dict) else None)
    if (job["project_id"] != project_id or ref is None
            or ref.get("project_summary") is not True):
        raise DocAiJobMissing("AI 作业不存在")
    out = {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "error_message": job["error_message"],
        "ready": False, "summary": "",
    }
    if job["status"] != "succeeded":
        return out
    raw = _ai_result_text(job)
    out.update({"ready": True, "summary": docai.clean_summary_output(raw)})
    return out


def _ai_ref(job) -> dict:
    try:
        refs = json.loads(job["input_refs_json"] or "[]")
    except (ValueError, TypeError):
        refs = []
    ref = refs[0] if isinstance(refs, list) and refs and isinstance(refs[0], dict) else None
    if not ref or not ref.get("doc_id") or not ref.get("operation") or not ref.get("base_version"):
        raise DocAiJobMissing("这条作业不是文档 AI 操作")
    return ref


def _ai_job_for_doc(doc, job_id: int):
    job = job_repo.get(job_id)
    if job is None:
        raise DocAiJobMissing("AI 作业不存在")
    ref = _ai_ref(job)
    if job["project_id"] != doc["project_id"] or int(ref["doc_id"]) != int(doc["id"]):
        raise DocAiJobMissing("AI 作业不存在")
    return job, ref


def _ai_result_text(job) -> str:
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    if path is None:
        raise docai.DocAiInvalid("作业成功了，但找不到可读的正文产物")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise docai.DocAiInvalid(f"读不到 AI 结果：{exc}") from exc
    if len(text.encode("utf-8")) > DOC_MAX_BYTES:
        raise docai.DocAiInvalid(
            f"AI 结果超过单份正文上限 {DOC_MAX_BYTES // 1024} KB，不能应用")
    return text


def doc_ai_job_view(job) -> dict:
    """提交后回给界面的那份摘要。"""
    ref = _ai_ref(job)
    return {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "operation": ref["operation"],
        "operation_label": ref.get("operation_label")
        or docai.operation_label(ref["operation"]),
        "apply_mode": ref.get("apply_mode", "replace_document"),
        "base_version": ref["base_version"],
        "selection_start": int(ref.get("selection_start") or 0),
        "selection_end": int(ref.get("selection_end") or 0),
        "provider_code": job["provider_code"], "model_code": job["model_code"],
        "error_code": job["error_code"], "error_message": job["error_message"],
    }


def doc_ai_preview(doc, job_id: int) -> dict:
    """作业状态 + “盘上正文 → 应用后正文”的统一 diff。

    文档在 AI 跑的过程中被改过时**不计算 diff、不允许应用**：
    这时按旧偏移拼回去会改错位置，宁可让人重新跑一次。
    """
    job, ref = _ai_job_for_doc(doc, job_id)
    base = read_content(doc)
    out = {
        "job_id": job["id"], "status": job["status"],
        "status_label": JOB_STATUSES.get(job["status"], job["status"]),
        "operation": ref["operation"],
        "operation_label": ref.get("operation_label")
        or docai.operation_label(ref["operation"]),
        "apply_mode": ref.get("apply_mode", "replace_document"),
        "base_version": ref["base_version"], "current_version": base["version"],
        "can_apply": False, "conflict": False,
        "diff": "", "content": "",
        "base_chars": len(base["content"]), "result_chars": 0, "applied_chars": 0,
        "note": "作业还没有成功结束；原文不会变化。",
        "error_code": job["error_code"], "error_message": job["error_message"],
    }
    if job["status"] != "succeeded":
        return out
    if base["version"] != ref["base_version"]:
        out["conflict"] = True
        if ref["operation"] == "scriptify":
            try:
                result = _ai_result_text(job)
                out["content"] = result
                out["result_chars"] = len(result)
                out["note"] = "原文档在运行期间已变动，不能覆盖原文档，但仍可另存为新剧本或复制结果。"
                return out
            except docai.DocAiInvalid:
                pass
        out["note"] = ("文档在 AI 运行期间被改过（版本已变），这次结果不能直接应用；"
                       "原文保持不动，需要的话重新跑一次。")
        return out
    try:
        result = _ai_result_text(job)
        applied = docai.apply_text(base["content"], result,
                                   ref.get("apply_mode", "replace_document"),
                                   int(ref.get("selection_start") or 0),
                                   int(ref.get("selection_end") or 0))
    except docai.DocAiInvalid as exc:
        out["note"] = str(exc)
        return out
    out.update({
        "can_apply": True, "diff": docai.diff_text(base["content"], applied),
        "content": result, "result_chars": len(result),
        "applied_chars": len(applied),
        "note": "版本一致，可以应用；写回时仍然过锁与冲突检查。",
    })
    return out
