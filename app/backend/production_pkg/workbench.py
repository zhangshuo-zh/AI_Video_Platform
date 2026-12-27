"""production workbench 业务域。"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from repositories.content import episodes, shots
from repositories.shot_choices import cut_history
from shot_generation import for_workbench
from .audio import _audio_wired

if TYPE_CHECKING:
    from services.artifact_state import ArtifactState


def _sign_view(row) -> dict:
    return {"decision": row["decision"], "note": row["note"], "anchor": row["anchor"],
            "signed_by": row["signed_by_name"] or "", "signed_at": row["signed_at"]}


def _job_rows(job_rows, states: dict[int, ArtifactState]) -> list[dict]:
    """把作业行摊成界面要的档案条目：签字与产物一起给。

    为什么在服务端拼：这些字段（谁签的、什么时候、产物叫什么、花了多少钱）
    分属 `job`／`review_item`／`result_paths_json` 三处，让浏览器各调一次再拼
    就是三次往返加一份前端口径——而前端那份口径迟早和后端对不上。
    """
    from services.production_pkg.production_cost import shot_meters
    import shot_quality
    import shot_continuity
    cache: dict = {}
    meters = shot_meters(job_rows) if job_rows and job_rows[0]["capability"] == "video" else {}
    out = []
    for job in job_rows:
        state = states[int(job["id"])]
        out.append({
            "job_id": int(job["id"]), "status": job["status"],
            "meter": meters.get(job["id"]),
            "quality": shot_quality.current(job, state),
            "continuity": shot_continuity.visible(job, state, cache) if job["capability"] == "video" else [],
            "capability": job["capability"], "provider": job["provider_code"],
            "model": job["model_code"], "execution_mode": job["execution_mode"],
            "created_at": job["created_at"], "finished_at": job["finished_at"],
            "elapsed_ms": job["elapsed_ms"], "cost_micros": job["cost_micros"],
            "currency": job["currency"], "billable_status": job["billable_status"],
            "error_code": job["error_code"], "error_message": job["error_message"],
            "attempt": job["attempt"], "retry_of_job_id": job["retry_of_job_id"],
            "rework_of_job_id": job["rework_of_job_id"],
            "params": job["params_json"], "artifacts": state.manifest,
            "artifact_version": state.version, "media_index": state.media_index,
            "review_id": state.binding["review_id"],
            "block_reason": state.block_reason, "whole_approved": state.whole_approved,
            "media_ok": state.usable, "sign": _sign_view(state.sign) if state.sign else None,
        })
    return out


def _rail_frames(index) -> dict[int, str]:
    """只取选镜条可预览的本站参考帧。沿用短集上限，不读取文件。"""
    if len(index) > 96:
        return {}
    refs: dict[int, str] = {}
    for row in index:
        path = (row["first_frame_image"] or "").strip().removeprefix("/files/")
        if (re.fullmatch(r"(?:shots/)?[0-9]+/[^\\?#]+", path)
                and not any(part in ("", ".", "..") for part in path.split("/"))):
            refs[row["id"]] = path
    return refs


def shot_workbench(shot_id: int, *, job_id: int | None = None, include_frame_refs: bool = False) -> dict:
    """单镜头生产工作台（任务书 §6.1 八段）。

    采用版优先。尚未采用时正式预览展示最近通过且有可用媒体的版本，手动合成核对最新成功视频，
    不回退到更早的通过版本。重新生成的模型、费用和环境另由生成预检说明。
    """
    import precheck
    import services
    from repositories.audio import clips as audio_repo
    from repositories.content import assets as asset_repo, variants as variant_repo
    from repositories.jobs import jobs as job_repo
    from services.artifact_state import load_artifact_states, matches_selection, media_index

    shot = shots.get(shot_id)
    if shot is None:
        return {"shot_id": int(shot_id), "error": "镜头不存在"}
    episode = episodes.get(int(shot["episode_id"]))
    project_id = int(episode["project_id"]) if episode else None

    window = 50

    def _jobs(capability: str):
        return job_repo.list([project_id] if project_id else None,
                             capability=capability, shot_id=shot_id, limit=window)

    image_jobs, video_jobs = _jobs("image"), _jobs("video")
    by_capability = {"image": image_jobs, "video": video_jobs}
    older = (job_repo.approved_shot_candidates(project_id, shot_id) if project_id is not None
             and any(len(group) == window for group in by_capability.values()) else [])

    def include_job(row):
        if row is None or row["project_id"] != project_id or row["shot_id"] != shot_id:
            return
        group = by_capability.get(row["capability"])
        if group is not None and all(item["id"] != row["id"] for item in group):
            group.append(row)

    target = job_repo.get(job_id) if job_id is not None else None
    include_job(target)
    # 成功视频可能被 50 条较新的失败记录挤出列表，仍要核验实际取片的作业。
    latest_video = job_repo.working_videos(int(shot["episode_id"]), shot_id=shot_id).get(shot_id)
    adopted = json.loads(shot["adopted_video_json"] or "null")
    # 候选读取原始审核状态，采用凭据单独核对，避免失效后无法重新选择同一作业的其他件。
    if adopted and latest_video:
        include_job(job_repo.get(latest_video["id"]))
    else:
        include_job(latest_video)
    visible_ids = {int(job["id"]) for jobs in by_capability.values() for job in jobs}
    sources = {int(job["rework_of_job_id"]) for jobs in by_capability.values() for job in jobs
               if job["rework_of_job_id"] is not None}
    missing_sources = sorted(sources - visible_ids, reverse=True)
    source_rows = job_repo.get_many(missing_sources, with_derived=False)
    for source_id in missing_sources:
        include_job(source_rows.get(source_id))
    states = load_artifact_states([*older, *image_jobs, *video_jobs], project_id=project_id)

    def _formal(capability):
        rows = [*by_capability[capability], *(job for job in older if job["capability"] == capability)]
        selected = max((job for job in rows if states[job["id"]].approved and states[job["id"]].usable),
                       key=lambda job: (str(job["finished_at"] or ""), int(job["id"])), default=None)
        include_job(selected)
        return selected

    formal_image, formal_video = _formal("image"), _formal("video")
    latest_id = int(latest_video["id"]) if latest_video is not None else None
    latest_state = states.get(latest_id) if latest_id is not None else None
    lost = bool(adopted and (not latest_state or latest_id is None
                             or not matches_selection(latest_state, adopted, latest_id)))
    signed_video = bool(latest_state and latest_state.approved and not lost)
    if adopted:
        formal_video = latest_video if signed_video else None

    asset_ids = sorted(services.shot_asset_ids(shot))
    variant_ids = sorted(services.shot_variant_ids(shot))
    loaded_assets = asset_repo.get_many(asset_ids) if asset_ids else {}
    loaded_variants = variant_repo.get_many(variant_ids) if variant_ids else {}
    stale_video = bool(latest_video and services.job_source_stale(
        latest_video, shot=shot, loaded_assets=loaded_assets, loaded_variants=loaded_variants, state=latest_state))
    refs = [{
        "id": int(row["id"]), "name": row["name"], "kind": row["kind"],
        "images": len(json.loads(row["ref_images"] or "[]")),
        "consistency_prompt": row["consistency_prompt"] or "",
        "updated_at": row["updated_at"]} for row in loaded_assets.values()]
    ref_variants = [{
        "id": int(v["id"]), "asset_id": int(v["asset_id"]),
        "name": v["name"], "variant_type": v["variant_type"], "prompt": v["prompt"] or "",
        "images": len(json.loads(v["ref_images"] or "[]"))
        if "ref_images" in v.keys() else 0,
        # `get_many` 给的是 sqlite3.Row，没有 `.get()`：这里必须按键取，
        # 并且要容得下"父资产已被删/不在这个项目里"。上一版写成 `.get("name", "")`，
        # 于是**任何引用了形态的镜头一打开工作台就 500**——六场景真跑时才炸出来。
        "parent_name": (loaded_assets[int(v["asset_id"])]["name"]
                        if int(v["asset_id"]) in loaded_assets else "")
        if v["asset_id"] else ""} for v in loaded_variants.values()]

    clips = (audio_repo.list(project_id, episode_id=int(shot["episode_id"]), shot_id=shot_id)
             if project_id else [])
    clips = [row for row in clips if row["mix_enabled"]]
    audio_wired = _audio_wired()

    check = precheck.shot_precheck(shot_id)
    generation_blockers = [i for i in check["items"] if i["level"] == precheck.BLOCK]
    blockers = []

    def block(code: str, text: str):
        blockers.append({"code": code, "level": precheck.BLOCK, "text": text,
                         "locate": {"shot_id": shot_id, "job_id": latest_id}})

    if lost:
        block("video.adoption", f"本集采用版 #{adopted['job_id']} 文件或签字已失效，请重新采用或撤回")
    elif latest_state is None:
        block("video.missing", "还没有成功的视频作业")
    else:
        if stale_video:
            block("video.source", "分镜或生成输入已变化，请在本集变更中确认沿用或返工")
        if not signed_video:
            code = "video.media" if media_index(latest_state.manifest, "video") is None else "video.review"
            block(code, f"作业 #{latest_id} {latest_state.block_reason or '当前版本尚未审核通过'}")
    compose_ready = {
        "job_id": latest_id,
        "media_ok": bool(latest_state and latest_state.usable),
        "can_generate": not generation_blockers, "generation_blockers": generation_blockers,
        # 展示口径：有没有一条签过通过的正式视频。
        "video_ok": formal_video is not None,
        # 与手动合成取片同一条。
        "signed_ok": signed_video,
        "source_ok": not stale_video,
        "audio_ok": all(c["status"] == "ready" for c in clips) if clips else True,
        "audio_note": ("" if not clips else
                       f"{sum(1 for c in clips if c['status'] != 'ready')} 条素材未就绪"),
        # 这一句只在**两条腿都没有分支**时才该出现；有分支就不该再说"未接入"，
        # 剩下的缺口（比如音乐默认轨没配）由 `audio_note` 那一格分开说。
        "engine_note": ("配音/音乐执行引擎尚未接入，仍可上传并使用已有音频"
                        if not any(v["runner_wired"] for v in audio_wired.values()) else ""),
        "blockers": blockers,
        "can_compose": not blockers,
    }

    index = shots.workbench_index(int(shot["episode_id"]))
    next_shot = next((nxt for current, nxt in zip(index, index[1:]) if current["id"] == shot_id), None)
    image_items, video_items = _job_rows(image_jobs, states), _job_rows(video_jobs, states)
    items_by_id = {item["job_id"]: item for item in image_items + video_items}
    return {
        "shot_id": shot_id, "project_id": project_id,
        "episode_id": int(shot["episode_id"]),
        "shot_index": [{"id": row["id"], "seq": row["seq"], "summary": row["summary"]} for row in index],
        "shot_frame_refs": _rail_frames(index) if include_frame_refs else {},
        "next_shot_id": int(next_shot["id"]) if next_shot is not None else None,
        "next_shot_revision": int(next_shot["revision"]) if next_shot is not None else None,
        "next_shot_first_frame_image": next_shot["first_frame_image"] if next_shot is not None else None,
        "setting": {
            "seq": int(shot["seq"]), "summary": shot["summary"],
            "prompt": shot["prompt"], "duration": float(shot["duration"]),
            "shot_size": shot["shot_size"] if "shot_size" in shot.keys() else "",
            "camera_move": shot["camera_move"] if "camera_move" in shot.keys() else "",
            "aspect": shot["aspect"] if "aspect" in shot.keys() else "",
            "style": shot["style"] if "style" in shot.keys() else "",
            "negative_prompt": (shot["negative_prompt"]
                                if "negative_prompt" in shot.keys() else ""),
            "trim_in_ms": int(shot["trim_in_ms"]) if "trim_in_ms" in shot.keys() else 0,
            "trim_out_ms": int(shot["trim_out_ms"]) if "trim_out_ms" in shot.keys() else 0,
            "transition": (shot["transition"] if "transition" in shot.keys() else "cut") or "cut",
            "first_frame_image": (shot["first_frame_image"]
                                  if "first_frame_image" in shot.keys() else ""),
            "last_frame_image": (shot["last_frame_image"]
                                 if "last_frame_image" in shot.keys() else ""),
            "revision": int(shot["revision"])},
        "refs": {"assets": refs, "variants": ref_variants,
                 "missing_assets": [a for a in asset_ids if a not in loaded_assets],
                 "missing_variants": [v for v in variant_ids if v not in loaded_variants]},
        "video_plan": for_workbench(shot, clips, refs),
        "keyframes": {"jobs": image_items,
                      "formal_job_id": (int(formal_image["id"]) if formal_image else None)},
        "videos": {"jobs": video_items, "cut_history": cut_history(shot_id), "adopted": adopted, "adoption_invalid": lost,
                   "formal_job_id": (int(formal_video["id"]) if formal_video else None),
                   "source_stale": stale_video},
        "audio": {"clips": [{"id": int(c["id"]), "kind": c["kind"],
                             "speaker": c["speaker"] or "", "text": c["text"],
                             "status": c["status"], "duration_ms": c["duration_ms"],
                             "job_status": c["job_status"] if "job_status" in c.keys() else ""}
                            for c in clips],
                  "engines": audio_wired},
        "preview": {
            "formal_video": items_by_id[int(formal_video["id"])] if formal_video else None,
            "formal_keyframe": items_by_id[int(formal_image["id"])] if formal_image else None},
        "review": {"signs": [{"job_id": key, **_sign_view(row), "current": row in state.current,
                              "base_version": row["base_version"]}
                             for key, state in states.items() if key in items_by_id for row in state.history],
                   # 待签列表必须是**普通 dict**：直接把 sqlite3.Row 塞进响应，
                   # FastAPI 的 JSON 序列化会在 `type_adapter.dump_json` 里炸
                   # （"Unable to serialize unknown type: sqlite3.Row"），
                   # 界面看到的就是一句 500。六场景真跑时这条是被签前那一屏撞出来的。
                   "pending": [{"job_id": int(j["id"]),
                                "prompt": j["prompt_snapshot"],
                                "finished_at": j["finished_at"]}
                               for j in video_jobs if j["status"] == "succeeded"
                               and not states[j["id"]].approved]},
        "compose_ready": compose_ready,
        "precheck": check,
    }
