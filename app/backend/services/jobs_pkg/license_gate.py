"""按作业的实际路线与所选权重核对商业发行许可。"""
import re

import adapters
from db import get_conn
from services.errors import JobInvalid


_RESTRICTED = re.compile(
    r"qwen[-_.]?image[-_.]?2[._]?1|flux[-_.]?2[-_.]?klein[-_.]?9b|"
    r"flux[-_.]?1[-_.]?dev|rmbg[-_.]?[23]", re.IGNORECASE)
_COMMERCIAL_TYPES = {"apache2", "mit", "commercial_ok", "comm_under_5m"}


def check_model_licenses(project_id: int, capability: str, mode: str, provider: str,
                         model: str, params: dict) -> None:
    with get_conn() as conn:
        project = conn.execute("SELECT commercial_mode FROM project WHERE id = ?", (project_id,)).fetchone()
        if project is None or project["commercial_mode"] != 1:
            return

        adapter = adapters.find(capability, mode, provider)
        names = {provider}
        if adapter:
            names.add(adapter.code)
            if mode == "cloud":
                names.update(adapter.aliases)
        placeholders = ",".join("?" for _ in names)
        collation = "COLLATE NOCASE" if mode == "cloud" else ""
        rows = conn.execute(
            f"""SELECT model_code, artifact_path, remote_model_id, license_type, license_review_status
                FROM model_registration WHERE capability = ? AND backend = ?
                  AND provider {collation} IN ({placeholders})""", (capability, mode, *names)
        ).fetchall()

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
