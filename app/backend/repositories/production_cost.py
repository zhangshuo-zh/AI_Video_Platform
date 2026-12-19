"""本集费用只读取必要的计量和归属列。外部回执不修改作业账单。"""
from job_media import SPLICE_MODEL
from db import get_conn, read_snapshot
from repositories.compositions import COMPOSITION_MODE_SQL


def snapshot(pid: int, eid: int, composition_id: int | None) -> dict:
    with read_snapshot() as conn:
        episode = conn.execute("SELECT id,seq FROM episode WHERE id=? AND project_id=?", (eid, pid)).fetchone()
        if not episode:
            return {}
        versions = [dict(r) for r in conn.execute(f"""
            SELECT c.id,c.version,c.job_id,c.duration_ms,{COMPOSITION_MODE_SQL} AS mode
            FROM composition c JOIN job j ON c.job_id=j.id
            WHERE c.project_id=? AND c.episode_id=? AND j.project_id=c.project_id
              AND j.episode_id=c.episode_id AND j.provider_code='ffmpeg' AND j.shot_id IS NULL
              AND j.capability='video' AND j.status='succeeded'
            ORDER BY c.version DESC
        """, (pid, eid))]
        chosen = next((v for v in versions if v['id'] == composition_id),
                      versions[0] if composition_id is None and versions else None)
        timeline = conn.execute("SELECT timeline_json FROM composition WHERE id=?", (chosen['id'],)
                                ).fetchone()[0] if chosen else None
        shots = [dict(r) for r in conn.execute("""
            SELECT id AS shot_id, seq, revision, substr(summary,1,120) AS summary
            FROM shot WHERE episode_id=? ORDER BY seq""", (eid,))]
        jobs = [dict(r) for r in conn.execute(f"""
            SELECT j.id,j.shot_id,j.capability,j.provider_code,j.model_code,j.status,j.execution_mode,
                j.queued_at,j.started_at,j.finished_at,j.elapsed_ms,j.billable_status,j.currency,j.actual_cost_micros,
                j.cost_micros,j.forecast_json,j.retry_of_job_id,j.rework_of_job_id,j.provider_request_id,
                CASE WHEN j.provider_code='comfyui' AND json_valid(j.resources_json)
                     THEN json_object('generation',json_extract(j.resources_json,'$.generation'),
                                      'provider',json_object('comfy_metrics',
                                          json_extract(j.resources_json,'$.provider.comfy_metrics'))) END AS resources_json,
                i.hourly_price_micros AS engine_rate,i.currency AS engine_currency,
                CASE WHEN j.shot_id IS NULL AND json_valid(j.segment_source_json)
                     THEN json_extract(j.segment_source_json,'$.shot_id') END AS segment_shot,
                CASE WHEN json_valid(j.resources_json) THEN json_extract(j.resources_json,'$.wall_ms') END AS wall_ms,
                CASE WHEN j.provider_code='local-import' OR (j.provider_code='ffmpeg'
                     AND j.model_code='{SPLICE_MODEL}') THEN j.params_json END AS import_params,
                j.result_paths_json
            FROM job j LEFT JOIN engine_instance i ON i.id=j.engine_instance_id
            WHERE j.project_id=? AND j.episode_id=? ORDER BY j.id DESC
        """, (pid, eid))]
        receipts = [dict(r) for r in conn.execute("""
            SELECT * FROM production_cost_receipt WHERE project_id=? AND episode_id=? ORDER BY original_seq,id
        """, (pid, eid))]
        requests = _requests(conn, pid) if receipts else set()
        return dict(episode_seq=episode['seq'], shots=shots, versions=versions, chosen=chosen, timeline=timeline,
                    jobs=jobs, receipts=receipts, requests=requests)


def _requests(conn, pid: int) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT provider_request_id FROM job WHERE project_id=? AND provider_request_id IS NOT NULL", (pid,))}


def known_requests(pid: int) -> set[str]:
    with get_conn() as conn:
        return _requests(conn, pid)


def insert(values: dict) -> str:
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM production_cost_receipt WHERE project_id=? AND prompt_id=?",
                                (values["project_id"], values["prompt_id"])).fetchone()
        if existing:
            return "reused" if all(existing[k] == v for k, v in values.items() if k != "updated_by") else "conflict"
        conn.execute("""
            INSERT INTO production_cost_receipt (
                project_id,episode_id,shot_id,original_seq,prompt_id,take,is_retake,currency,
                hourly_micros,execution_us,wait_us,transfer_us,submitted,finished,updated_by
            ) VALUES (
                :project_id,:episode_id,:shot_id,:original_seq,:prompt_id,:take,:is_retake,:currency,
                :hourly_micros,:execution_us,:wait_us,:transfer_us,:submitted,:finished,:updated_by
            )
        """, values)
        return "added"


def get_receipt(pid: int, eid: int, receipt_id: int):
    with get_conn() as conn:
        return conn.execute("""
            SELECT * FROM production_cost_receipt WHERE id=? AND project_id=? AND episode_id=?
        """, (receipt_id, pid, eid)).fetchone()


def link(receipt_id: int, job_id: int | None, user_id: int, revision: int) -> bool:
    with get_conn() as conn:
        return conn.execute("""
            UPDATE production_cost_receipt SET job_id=?,unused=?,revision=revision+1,
               updated_by=?,updated_at=datetime('now','localtime') WHERE id=? AND revision=?
        """, (job_id, int(job_id is None), user_id, receipt_id, revision)).rowcount == 1
