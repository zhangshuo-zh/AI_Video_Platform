"""只按授权项目读取近期成功样本。先限行再取资源回执，避免扫描所有作业的大字段。"""
from db import get_conn


def successes(project_id: int) -> list:
    with get_conn() as conn:
        return conn.execute("""
          WITH ranked AS (
              SELECT id, ROW_NUMBER() OVER (
                  PARTITION BY capability, execution_mode, provider_code, model_code, engine_instance_id
                  ORDER BY id DESC) AS rn
              FROM job
              WHERE project_id=? AND status='succeeded'
                AND capability IN ('text','image','video','tts','music')
          )
          SELECT j.id, j.capability, j.execution_mode, j.provider_code, j.model_code,
                 j.engine_instance_id, j.elapsed_ms, j.resources_json, j.cost_micros,
                 j.actual_cost_micros, j.currency, j.finished_at
          FROM ranked r JOIN job j ON j.id=r.id
          WHERE r.rn<=6 ORDER BY j.id DESC LIMIT 300
        """, (project_id,)).fetchall()
