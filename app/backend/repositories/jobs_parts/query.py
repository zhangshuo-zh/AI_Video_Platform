from __future__ import annotations

import sqlite3

from asset_generation_refs import parse_refs
from job_media import SPLICE_MODEL
from db import get_conn

from .common import ARTIFACT_RECEIPT_SQL, clamp_limit


# 只让属于本镜的成功视频进入工作版。选择已失效时 JOIN 不命中，禁止 COALESCE 回退。
_WORKING_VIDEO = """CASE WHEN s.adopted_video_json IS NULL THEN g.media_id
                         ELSE json_extract(s.adopted_video_json, '$.job_id') END"""


class JobsQueryMixin:

    def approved_shot_candidates(self, project_id: int, shot_id: int) -> list[sqlite3.Row]:
        """历史窗口已满时补查曾签通过的作业。签字是否仍生效由服务按当版清单复核。"""
        with get_conn() as conn:
            return conn.execute(
                """SELECT j.* FROM job j
                    WHERE j.project_id = ? AND j.shot_id = ? AND j.status = 'succeeded'
                      AND j.capability IN ('image', 'video')
                      AND EXISTS (SELECT 1 FROM review_item r
                                   WHERE r.project_id = j.project_id AND r.target_kind = 'job'
                                     AND r.target_id = j.id AND r.decision = 'approved')""",
                (project_id, shot_id),
            ).fetchall()

    def recent_asset_generations(self, project_id: int, operations: tuple[str, ...],
                                 *, asset_id: int | None = None,
                                 limit: int = 12) -> list[sqlite3.Row]:
        """归属条件先于 LIMIT；沿用同一个解析器兼容旧 JSON 与重复引用。

        用连接局部的确定性 SQL 函数避免再实现一份 JSON 解析语义：旧引用的
        顺序、空白、数字写法和脏项处理都与预览一致。项目条件仍走现有索引，
        按 id 倒序返回（SQLite 可使用临时排序）；不取固定候选窗口，也不加索引。
        """
        wanted = frozenset(operations)
        target = int(asset_id) if asset_id is not None else None

        def matches(raw):
            ref = parse_refs({"input_refs_json": raw})
            return (ref["operation"] in wanted
                    and (target is None or ref["asset_id"] == target))

        with get_conn() as conn:
            conn.create_function("asset_generation_matches", 1, matches, deterministic=True)
            try:
                return conn.execute(
                    """SELECT * FROM job WHERE project_id = ?
                         AND asset_generation_matches(input_refs_json)
                       ORDER BY id DESC LIMIT ?""",
                    (int(project_id), clamp_limit(limit)),
                ).fetchall()
            finally:
                conn.create_function("asset_generation_matches", 1, None)


    def shot_job_aggregates(self, episode_id: int, project_id: int) -> list[sqlite3.Row]:
        """每镜每能力仅一行。先按项目与集分组，再读取最新状态和最新成功媒体。"""
        with get_conn() as conn:
            return conn.execute(
                f"""WITH grouped AS (
                       SELECT shot_id, capability, COUNT(*) AS total, MAX(id) AS latest_id,
                              MAX(CASE WHEN status = 'succeeded' AND capability IN ('video', 'image')
                                       THEN id END) AS media_id
                         FROM job
                        WHERE project_id = ? AND episode_id = ? AND shot_id IS NOT NULL
                        GROUP BY shot_id, capability
                   )
                   SELECT g.shot_id, g.capability, g.total, g.latest_id, latest.status,
                          g.media_id AS latest_media_id, j.id AS media_id,
                          CASE WHEN g.capability='video' THEN s.adopted_video_json END AS cut_binding,
                          j.result_paths_json, j.source_version, j.source_inputs_json, j.source_action_json,
                          {ARTIFACT_RECEIPT_SQL}
                     FROM grouped g
                     JOIN shot s ON s.id=g.shot_id
                     JOIN job latest ON latest.id = g.latest_id
                     LEFT JOIN job j ON j.id = CASE WHEN g.capability='video' THEN {_WORKING_VIDEO}
                                                   ELSE g.media_id END
                          AND j.shot_id=s.id AND j.project_id=latest.project_id
                          AND j.episode_id=s.episode_id AND j.capability=g.capability AND j.status='succeeded'""",
                (project_id, episode_id),
            ).fetchall()


    def working_videos(self, episode_id: int | list[int], *, review_only: bool = False,
                       shot_id: int | None = None
                       ) -> dict[int, sqlite3.Row]:
        """手动合成、分镜与字幕的选片，显式采用优先，未选择的镜头沿用最新成功。"""
        ids = sorted(set(episode_id)) if isinstance(episode_id, list) else [episode_id]
        if not ids:
            return {}
        fields = (f"j.id, j.project_id, j.shot_id, j.status, j.capability, j.result_paths_json, {ARTIFACT_RECEIPT_SQL}"
                  if review_only else "j.*")
        # 单镜预检和切镜只读取当前镜，仍沿用同一条采用及归属校验。
        scope = "shot_id = ?" if shot_id is not None else "shot_id IS NOT NULL"
        params = [*ids, shot_id] if shot_id is not None else ids
        with get_conn() as conn:
            rows = conn.execute(f"""
                WITH grouped AS (
                    SELECT shot_id, MAX(id) AS media_id FROM job
                    WHERE episode_id IN ({','.join('?' for _ in ids)}) AND {scope}
                      AND capability='video' AND status='succeeded' GROUP BY shot_id
                )
                SELECT {fields}, s.adopted_video_json AS cut_binding
                FROM grouped g JOIN shot s ON s.id=g.shot_id JOIN episode e ON e.id=s.episode_id
                JOIN job j ON j.id={_WORKING_VIDEO} AND j.shot_id=s.id AND j.episode_id=e.id
                          AND j.project_id=e.project_id AND j.capability='video' AND j.status='succeeded'
            """, params).fetchall()
        return {row["shot_id"]: row for row in rows}


    def _latest_by_shot(self, episode_id: int | list[int], capability: str,
                        statuses: tuple[str, ...] | None = None, *, review_only: bool = False
                        ) -> dict[int, sqlite3.Row]:
        """每镜 id 最大的那条作业；`statuses` 给了就只在这些状态里取。

        「这一镜用哪条」与「这一镜卡在哪」只差一个状态过滤，SQL 形状必须
        一模一样——各写一份，迟早一处按 `MAX(id)`、另一处按 `finished_at`。
        """
        episode_ids = sorted(set(episode_id)) if isinstance(episode_id, list) else [int(episode_id)]
        if not episode_ids:
            return {}
        episodes = ",".join("?" for _ in episode_ids)
        fields = (f"j.id, j.project_id, j.shot_id, j.status, j.capability, j.result_paths_json, {ARTIFACT_RECEIPT_SQL}"
                  if review_only else "j.*")
        sql = f"""SELECT {fields} FROM job j
                   JOIN (SELECT shot_id, MAX(id) AS mid FROM job
                          WHERE episode_id IN ({episodes}) AND capability = ?
                            AND shot_id IS NOT NULL{{extra}}
                          GROUP BY shot_id) t ON t.mid = j.id"""
        args: list = [*episode_ids, capability]
        if statuses:
            marks = ",".join("?" for _ in statuses)
            sql = sql.format(extra=f" AND status IN ({marks})")
            args += list(statuses)
        else:
            sql = sql.format(extra="")
        with get_conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        return {int(row["shot_id"]): row for row in rows}

    def splice_tasks(self, project_id: int, shot_id: int) -> list[sqlite3.Row]:
        with get_conn() as conn:
            return list(conn.execute(f"""
                SELECT id, status, error_message, progress, params_json, elapsed_ms, rework_of_job_id
                FROM job WHERE project_id=? AND shot_id=? AND provider_code='ffmpeg'
                  AND model_code='{SPLICE_MODEL}' AND superseded_by_job_id IS NULL
                ORDER BY (status IN ('queued','starting','running','cancel_requested')) DESC, id DESC
                LIMIT 10""", (project_id, shot_id)))

    def working_visuals(self, episode_id: int, shot_rows: list) -> dict[int, sqlite3.Row]:
        """影响分析以工作版为准。尚无视频时可复核关键帧，失效的采用版不回退。"""
        videos = self.working_videos(episode_id)
        missing = {s["id"] for s in shot_rows if not s["adopted_video_json"] and s["id"] not in videos}
        if missing:
            images = self._latest_by_shot(episode_id, "image", ("succeeded",))
            videos.update({sid: item for sid, item in images.items() if sid in missing})
        return videos

    def latest_succeeded_videos_by_shot(self, episode_id: int) -> dict[int, sqlite3.Row]:
        """这一集每一镜**最新一条成功的视频作业**。键是 shot_id。

        只查最新试拍。工作版使用 working_videos。
        失败的尝试不进来看——它本来就没有产物可用。
        """
        return self._latest_by_shot(episode_id, "video", ("succeeded",))


    def latest_succeeded_videos_by_episodes(self, episode_ids: list[int], *, review_only: bool = False) -> dict[int, sqlite3.Row]:
        """跨集批量读，复用同一个 MAX(id) 选择器，不按集循环回库。"""
        return self._latest_by_shot(episode_ids, "video", ("succeeded",), review_only=review_only)


    def video_reference_receipts(self, project_id: int) -> list[sqlite3.Row]:
        """成功的视频作业中，执行器明确记录了帧输入的回执。"""
        with get_conn() as conn:
            return conn.execute(
                """SELECT j.id AS job_id, j.shot_id, j.resources_json, s.seq,
                          s.episode_id, s.first_frame_image, s.last_frame_image,
                          e.seq AS episode_seq
                     FROM job j JOIN shot s ON s.id = j.shot_id
                     JOIN episode e ON e.id = s.episode_id AND e.project_id = j.project_id
                    WHERE j.project_id = ? AND j.status = 'succeeded'
                      AND j.capability = 'video'
                      AND CASE WHEN json_valid(j.resources_json) THEN
                          json_extract(j.resources_json, '$.runner') = 'mlx-video' END
                    ORDER BY j.id DESC""",
                (project_id,),
            ).fetchall()

    def submission_counts(self, project_ids: list[int] | None) -> list[dict]:
        """谁提交了多少条作业（按 `created_by` 分组）。

        这一条只回答"谁按了提交"，不回答"谁干了多少活"：作业数不等于产量
        （一次批量重投会算成同一个人的多条），也不等于时长。界面上必须把这句
        限制一起显示出来——平台的可查事实只有 `created_by` 这类弱引用，
        没有操作审计（设计稿 §8 明写不做），把它当绩效读数就是编。
        """
        args: list[int] = []
        if project_ids is None:
            where = "1"
        elif not project_ids:
            where = "0"
        else:
            marks = ",".join("?" for _ in project_ids)
            where, args = f"project_id IN ({marks})", list(project_ids)
        with get_conn() as conn:
            rows = conn.execute(
                f"""SELECT j.created_by AS user_id,
                           u.display_name AS name,
                           COUNT(*) AS n,
                           SUM(CASE WHEN j.status = 'succeeded' THEN 1 ELSE 0 END) AS ok,
                           SUM(COALESCE(j.elapsed_ms, 0)) AS busy_ms
                      FROM job j LEFT JOIN app_user u ON u.id = j.created_by
                     WHERE {where}
                     GROUP BY j.created_by, u.display_name
                     ORDER BY n DESC, j.created_by""", args).fetchall()
        return [dict(r) for r in rows]


    def recent_result_paths(self, project_id: int, *, capability: str = "video",
                            shot_bound: bool | None = True, provider: str | None = None,
                            exclude_provider: str | None = None,
                            limit: int = 20) -> list[str]:
        """这个项目最近若干条**成功作业**的产物清单原文（给磁盘估算取样）。

        三种典型大小要分开取，否则数字会自己骗自己：成片作业的 `capability` 也是
        `video`，混进"每镜平均"会把平均值抬高一到两个数量级（本机实测：一镜
        640×352 约 0.17 MB，一次成片约 5.6 MB）。所以镜头样本要求挂在具体镜头上
        且排除 `ffmpeg`，成片样本正好反过来。只取 `succeeded`——失败的作业没有
        可量的文件。
        """
        sql = ["SELECT result_paths_json FROM job WHERE project_id = ?",
               "AND capability = ? AND status = 'succeeded'"]
        args = [int(project_id), capability]
        if shot_bound is True:
            sql.append("AND shot_id IS NOT NULL")
        elif shot_bound is False:
            sql.append("AND shot_id IS NULL")
        if provider:
            sql.append("AND provider_code = ?")
            args.append(provider)
        if exclude_provider:
            sql.append("AND provider_code <> ?")
            args.append(exclude_provider)
        sql.append("ORDER BY id DESC LIMIT ?")
        args.append(int(limit))
        with get_conn() as conn:
            rows = conn.execute(" ".join(sql), args).fetchall()
        return [r["result_paths_json"] or "[]" for r in rows]


    def latest_jobs_by_shot(self, episode_id: int | list[int],
                            capability: str = "video") -> dict[int, sqlite3.Row]:
        """这一集每一镜的**最后一条**该能力的作业（不分状态）。键是 shot_id。

        为什么要单独这一条：「这一镜现在卡在什么状态」必须只有一个答案出处。
        批重投、下一步任务与统计都读它——各处自己写一遍"取最新一条"，
        就会出现一处按 `MAX(id)`、另一处按 `finished_at`，
        于是同一个镜头在这两个页面上一个说"卡住"、一个说"没事"。
        """
        return self._latest_by_shot(episode_id, capability)
