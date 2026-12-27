"""production board 业务域。"""
from __future__ import annotations

from repositories.content import episodes
from repositories.production import production
from schemas.enums import DOC_KINDS

from .state import DOING, DONE, FAILED, NEEDS, PENDING, STAGES, _stage
from .audio import _audio_wired, audio_stage
from .episode_progress import EpisodeProgress, episode_progresses
from .handoffs import production_handoffs
from .delivery import delivery_stages, episode_deliveries


def episode_board(project_id: int, episode_id: int, *, include_shot_tasks: bool = False,
                  delivery: dict | None = None) -> dict:
    """一集的生产总览：九阶段 ＋ 阻塞 ＋ 下一步。"""
    episode = episodes.get(episode_id)
    if episode is None or int(episode["project_id"]) != int(project_id):
        return {"episode_id": episode_id, "stages": [], "next_tasks": [],
                "error": "这一集不属于该项目"}

    deliveries = ({episode_id: delivery} if delivery is not None
                  else episode_deliveries(project_id, episode_id))
    return production_boards(project_id, [episode], deliveries, episode_id, include_shot_tasks)[0]


def production_boards(project_id: int, episode_rows: list, deliveries: dict[int, dict],
                      current_id: int | None, include_shot_tasks: bool,
                      *, project_scope: bool = False, audio_wired: dict | None = None) -> tuple[dict, list[dict]]:
    """项目和单集共用阶段判定。只交接目标集的逐镜任务，其他集仅保留统计。"""
    rows = {int(e["id"]): e for e in episode_rows
            if e["project_id"] == project_id and e["id"] in deliveries
            and (project_scope or e["id"] == current_id)}
    current: dict = {"stages": [], "next_tasks": []}
    if current_id is not None and current_id not in rows:
        current.update(episode_id=current_id, error="这一集不属于该项目或已删除")
    if not rows:
        return current, []
    ids = list(rows)
    docs = production.documents_by_episode(ids)
    runs = production.extractions_by_episode(ids)
    progress = episode_progresses(project_id, ids)
    checks = production.attention_by_episode(project_id, ids)
    audio = production.audio_by_episode(ids)
    wired = _audio_wired() if audio_wired is None else audio_wired
    groups: dict[str, list[dict]] = {s["key"]: [] for s in STAGES}
    for eid, episode in rows.items():
        board = _build_board(episode, docs[eid], runs[eid], progress[eid], checks[eid],
                             audio[eid], deliveries[eid], wired, include_shot_tasks and eid == current_id)
        if eid == current_id:
            current = board
        if project_scope:
            for stage in board["stages"]:
                row = {k: stage[k] for k in ("status", "done", "total", "pending", "failed", "blocked", "note", "entry")}
                groups[stage["key"]].append({"episode_id": eid, **row})
    if not project_scope:
        return current, []
    referenced: set[int] = set()
    missing: set[int] = set()
    for item in progress.values():
        referenced.update(item.assets)
        missing.update(item.incomplete_assets)
    return current, [_rollup(key, items, referenced, missing) for key, items in groups.items()]


def _rollup(key: str, items: list[dict], referenced: set[int], missing: set[int]) -> dict:
    """项目资产按 ID 取并集。任一分集缺所需形态或用途，该资产仍待补。"""
    totals = {field: sum(item[field] for item in items)
              for field in ("done", "total", "pending", "blocked", "failed")}
    if key == "assets":
        totals.update(done=len(referenced - missing), total=len(referenced), pending=len(missing))
    complete = sum(row["status"] == DONE for row in items)
    attention = sum(row["status"] in (FAILED, NEEDS) or bool(row["blocked"] or row["failed"])
                    for row in items)
    return dict(key=key, **totals, completed_episodes=complete, attention_episodes=attention,
                per_episode=items)


def _build_board(episode, docs: dict, runs: dict, progress: EpisodeProgress, checks: dict, audio: dict,
                 comp: dict, audio_wired: dict, include_shot_tasks: bool) -> dict:
    episode_id = int(episode["id"])
    doc_total = sum(docs.values())
    attention = len(checks)
    total_shots = progress.total

    # 1) 原稿准备只统计是否建稿，不断言已改编或正文已定稿。
    script_done = 1 if doc_total else 0
    source = {"module": "writing", "sub": 1 if docs.get("script") and not docs.get("novel") else 0}
    stages = [_stage("script", status=DONE if script_done else PENDING,
                     done=script_done, total=1, entry=source,
                     note=("、".join(f"{DOC_KINDS.get(k, k)} {v}" for k, v in sorted(docs.items()))
                           if doc_total else "这一集还没有文档"))]

    # 2) 内容解析：区分待处理 / 排队或运行中 / 解析失败 / 成功无候选 / 待处置 / 已处置
    novel_only = bool(docs.get("novel") and not docs.get("script"))
    if runs["runs"] == 0:
        hint = ("可从小说或剧本提取候选" if docs.get("novel") and docs.get("script") else
                "可从小说提取候选，也可先改编为剧本" if docs.get("novel") else
                "可从剧本提取分镜与资产" if docs.get("script") else "先导入小说或新建剧本")
        parse = _stage("parse", status=PENDING, total=0, entry=source, note=hint)
    elif runs["pending"]:
        parse = _stage("parse", status=NEEDS, total=runs["items"],
                       pending=runs["pending"],
                       done=runs["items"] - runs["pending"],
                       note=f"{runs['pending']} 条候选待处置")
    elif runs.get("active"):
        parse = _stage("parse", status=DOING, total=runs["items"],
                       done=runs["items"], note="内容解析任务排队或运行中")
    elif (runs.get("latest_run_status") in ("failed", "parse_failed")
          or runs.get("latest_job_status") in ("failed", "cancelled")) and runs["items"] == 0:
        parse = _stage("parse", status=FAILED, total=0,
                       note="内容解析失败，请查看作业日志后重试")
    elif runs["items"] == 0:
        parse = _stage("parse", status=DONE, total=0,
                       done=0, note="解析完成，暂未提取到新候选")
    else:
        parse = _stage("parse", status=DONE, total=runs["items"],
                       done=runs["items"], note="候选已全部处置")
    stages.append(parse)

    stages.extend([progress.asset_stage(), progress.storyboard_stage()])

    # 视频与审核都以各镜当前作业为准，历史退回留在版本记录中。
    succeeded, running = progress.succeeded, progress.running
    failed = sum(t["group"] == "failed" for t in progress.tasks)
    video_status = (PENDING if total_shots == 0 else
                    FAILED if failed and succeeded + failed >= total_shots and succeeded < total_shots
                    else DONE if succeeded >= total_shots and total_shots else
                    DOING if running or succeeded else NEEDS)
    stages.append(_stage(
        "video", status=video_status, done=succeeded, total=total_shots,
        pending=max(total_shots - succeeded - failed, 0), failed=failed,
        note=(f"{total_shots - succeeded} 镜当前没有可用视频"
              f"{'，' + str(running) + ' 条在队列里' if running else ''}"
              if total_shots else "先有分镜再生成")))

    # 6) 配音和混音按本集实际登记的素材计算，分镜描述不能证明需要配音。
    stages.append(audio_stage(audio, audio_wired))

    # 7) 本集可审的镜头只统计当版，账单核对单列。
    review_total = succeeded
    review_pending = sum(bool(t.get("can_review")) for t in progress.tasks)
    review_note = f"{review_pending} 镜待审或待返工" if review_total else "还没有可审的产物"
    results = sum(value == "result" for value in checks.values())
    if results:
        review_note += f"，{results} 条结果待核对"
    if attention > results:
        review_note += f"，{attention - results} 笔费用待对账"
    stages.append(_stage(
        "review",
        status=NEEDS if review_pending or attention else DONE if review_total else PENDING,
        done=max(review_total - review_pending, 0), total=review_total,
        pending=review_pending, blocked=attention,
        note=review_note))

    stages.extend(delivery_stages(comp))

    return {"episode_id": episode_id, "episode_seq": int(episode["seq"]),
            "episode_title": episode["title"] or "",
            "shots": total_shots, "stages": stages,
            "next_tasks": next_tasks(stages),
            "handoffs": (production_handoffs(progress, stages, comp, checks, audio, novel_only=novel_only)
                         if include_shot_tasks else []),
            "shot_tasks": progress.tasks if include_shot_tasks else [],
            "counts": {"documents": doc_total, "extraction_pending": runs["pending"],
                       "assets_referenced": len(progress.assets),
                       "videos_succeeded": succeeded, "videos_failed": failed,
                       "videos_retryable": progress.retryable,
                       "unsigned": review_pending, "attention": attention,
                       "composition_versions": comp["versions"]}}


def next_tasks(stages: list[dict]) -> list[dict]:
    """把阶段里真实的缺口翻译成"下一步做什么"。

    排序按严重度：阻塞 → 失败 → 待处理数量 → 已完成的不列。
    每条都带 `stage` 与入口，界面点一下就跳到该做事的页面；
    没有缺口时返回空清单，界面写"这一集没有待办"，不编一条假任务。
    """
    out = []
    for st in stages:
        if st["status"] in (DONE, PENDING) and not st["blocked"] and not st["failed"]:
            continue
        if st["key"] == "audio" and not st.get("entry", {}).get("action", ""):
            # 没接线的阶段不进"下一步"，只在阶段表里说明原因
            continue
        count = st["blocked"] or st["failed"] or st["pending"]
        out.append({"stage": st["key"], "label": st["label"],
                    "count": count, "status": st["status"],
                    "note": st["note"], "entry": st["entry"]})
    order = {FAILED: 0, NEEDS: 1, DOING: 2}
    out.sort(key=lambda x: (order.get(x["status"], 3), -int(x["count"] or 0)))
    return out


def project_overview(project_id: int, *, current_episode_id: int | None = None,
                     episode_rows: list | None = None, deliveries: dict[int, dict] | None = None) -> dict:
    """项目层概览：几集、几镜、进度分布、当前制作集。

    有片按历史产出统计。另按需调用 production_boards 批量计算各集当前阶段。
    """
    rows = episode_rows if episode_rows is not None else episodes.list_by_project(project_id)
    progress = production.episode_progress(project_id)
    if deliveries is None:
        deliveries = episode_deliveries(project_id)
    per_episode = []
    for ep in rows:
        eid = int(ep["id"])
        if eid not in deliveries:  # 两次读取之间已删除
            continue
        delivery = deliveries[eid]
        per_episode.append({
            "episode_id": eid, "seq": int(ep["seq"]), "title": ep["title"] or "",
            "status": ep["status"], **progress.get(eid, {"shots": 0, "videos_succeeded": 0}),
            "composition_versions": delivery["versions"], "delivery_mode": delivery["delivery_mode"],
            "preview_confirmed": delivery["preview_confirmed"], "delivered": delivery["delivered"],
            "target_version": delivery["latest_version"], "target_composition_id": delivery.get("composition_id"),
            "quality_status": delivery["quality_status"], "package_revision": delivery.get("package_revision"),
        })
    total_eps = len(per_episode)
    delivered = sum(1 for e in per_episode if e["delivered"])
    current = next((e for e in per_episode
                    if current_episode_id and e["episode_id"] == int(current_episode_id)),
                   None)
    return {"project_id": int(project_id), "episodes": total_eps,
            "delivered_episodes": delivered,
            "progress": round(delivered / total_eps * 100, 1) if total_eps else 0.0,
            "current": current, "per_episode": per_episode,
            "assets": production.asset_gaps(int(project_id))}
