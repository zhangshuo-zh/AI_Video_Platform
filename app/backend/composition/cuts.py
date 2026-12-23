"""本集采用与非破坏性剪辑。候选签字和历史成片保持原样。"""
from __future__ import annotations

import jobfiles
from composition import validators
from composition.timing import trim_window as trim_window
from db import transaction
from repositories import shot_choices
from repositories.content import shots
from repositories.jobs import jobs
from schemas.content import ShotCutIn
from services.artifact_state import load_artifact_states
from services.content_operations import ContentOperationError
from services.jobs_pkg.source import job_source_stale


def _choice(project_id: int, shot_id: int, form: ShotCutIn, *, probe: bool, restoring: bool = False) -> tuple:
    shot = shots.get(shot_id)
    if shot is None or shot["revision"] != form.expected_revision:
        raise ContentOperationError(409, "镜头已修改，请刷新后重试")
    start = shot["trim_in_ms"] if form.trim_in_ms is None else form.trim_in_ms
    end = shot["trim_out_ms"] if form.trim_out_ms is None else form.trim_out_ms
    transition = form.transition or shot["transition"]
    pick = form.selection
    if not pick:
        if not restoring and (start, end, transition) != (shot["trim_in_ms"], shot["trim_out_ms"], shot["transition"]):
            raise ContentOperationError(422, "撤回时保留原剪点，请在粗剪区另行修改")
        return None, start, end, transition, 0
    job = jobs.get(pick.job_id)
    if (not job or job["project_id"] != project_id or job["episode_id"] != shot["episode_id"]
            or job["shot_id"] != shot_id or job["capability"] != "video" or job["status"] != "succeeded"):
        raise ContentOperationError(422, "只能采用本镜成功的视频作业")
    if job_source_stale(job, shot):
        raise ContentOperationError(409, "源内容已变，请核对本集工作版或更换已签素材")
    state = load_artifact_states([job], project_id=project_id, verify=probe)[pick.job_id]
    if not state.approved:
        raise ContentOperationError(422, state.block_reason or "请先审核通过该文件")
    binding = {"job_id": pick.job_id, **state.binding, "source_version": job["source_version"]}
    if not pick.model_dump().items() <= binding.items():
        raise ContentOperationError(409, "选择的文件或签字已变化，请刷新后重新选择")
    duration = 0
    if probe:
        target = jobfiles.resolve_artifact(state.media_path)
        if target is None:
            raise ContentOperationError(422, "采用文件不在了")
        try:
            info = validators.inspect(target)
            if not info["has_video"]:
                raise ValueError("该文件没有视频流")
            duration = int(info["duration_ms"] or 0)
            trim_window(start, end, duration, strict=True)
        except (validators.MediaInvalid, ValueError) as exc:
            raise ContentOperationError(422, str(exc)) from exc
    return binding, start, end, transition, duration


def restore(project_id: int, shot_id: int, version: int, revision: int) -> dict:
    history = shot_choices.cut_history(shot_id, version)
    if not history:
        raise ContentOperationError(404, "本镜头没有这条选片历史")
    entry = history[0]
    form = ShotCutIn(expected_revision=revision, **{
        key: entry[key] for key in ("selection", "trim_in_ms", "trim_out_ms", "transition")})
    return save(project_id, shot_id, form, restoring=True)


def save(project_id: int, shot_id: int, payload: ShotCutIn, *, restoring: bool = False) -> dict:
    # 探测和完整读盘在写锁外。锁内复核修订、签字、来源及选件。
    choice = _choice(project_id, shot_id, payload, probe=True, restoring=restoring)
    selected, start, end, transition, duration = choice
    binding = {**selected, "raw_duration_ms": duration} if selected else None
    with transaction() as conn:
        if choice[:-1] != _choice(project_id, shot_id, payload, probe=False, restoring=restoring)[:-1]:
            raise ContentOperationError(409, "镜头或文件已变化，请刷新后重试")
        shot_choices.snapshot(conn, shot_id, payload.expected_revision)
        if not shots.save_cut(
                shot_id, payload.expected_revision, binding, trim_in_ms=start, trim_out_ms=end,
                transition=transition):
            raise ContentOperationError(409, "镜头或文件已变化，请刷新后重试")
    return {"shot_id": shot_id, "revision": payload.expected_revision + 1, "adopted": binding,
            "trim_in_ms": start, "trim_out_ms": end, "transition": transition,
            "history": shot_choices.cut_history(shot_id)}
