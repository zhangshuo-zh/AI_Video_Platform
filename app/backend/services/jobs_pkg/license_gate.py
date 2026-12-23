"""按作业的实际路线与所选权重核对商业发行许可。"""
import re

import adapters
from repositories.job_inputs import commercial_licenses
from services.errors import JobInvalid


_RESTRICTED = re.compile(
    r"qwen[-_.]?image[-_.]?2[._]?1|flux[-_.]?2[-_.]?klein[-_.]?9b|"
    r"flux[-_.]?1[-_.]?dev|rmbg[-_.]?[23]", re.IGNORECASE)
_COMMERCIAL_TYPES = {"apache2", "mit", "commercial_ok", "comm_under_5m"}


def check_model_licenses(project_id: int, capability: str, mode: str, provider: str,
                         model: str, params: dict) -> None:
    if mode == "local" and (params.get("lora") or params.get("workflow_json")):
        from services.training_pkg.lora_use import check_release
        check_release(params, project_id)
    adapter = adapters.find(capability, mode, provider)
    names = {provider}
    if adapter:
        names.add(adapter.code)
        if mode == "cloud":
            names.update(adapter.aliases)
    rows = commercial_licenses(project_id, capability, mode, names)
    if rows is None:
        return

    for selected in (model, params.get("checkpoint"), params.get("lora")):
        if not isinstance(selected, str) or not selected.strip():
            continue
        selected = selected.strip()
        matches = [row for row in rows if selected in
                   (row["model_code"], row["artifact_path"], row["remote_model_id"])]
        if not matches and _RESTRICTED.search(selected):
            raise JobInvalid(f"不允许在商业发行项目中提交受限模型「{selected}」：缺少已批准的商用许可证登记")
        for row in matches:
            restricted_name = any(_RESTRICTED.search(row[field])
                                  for field in ("model_code", "artifact_path", "remote_model_id"))
            if (row["license_review_status"] != "approved"
                    or row["license_type"] in {"research_only", "non_commercial"}
                    or (restricted_name and row["license_type"] not in _COMMERCIAL_TYPES)):
                raise JobInvalid(f"不允许在商业发行项目中提交模型「{selected}」："
                                 f"许可证 {row['license_type']}，审查状态 {row['license_review_status']}")
