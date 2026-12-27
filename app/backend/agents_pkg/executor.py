"""智能体中心：worker 节拍推进（tick）与运行控制（pause / resume / cancel）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

from config import WORKER_LEASE_SECONDS
from db import transaction
from lease_heartbeat import heartbeat

import agent_tools
import jobfiles
from agents_pkg.constants import (
    AgentConflict,
    AgentInvalid,
    AgentNotFound,
    JOB_TERMINAL_FAILED,
    MAX_STEPS_PER_TICK,
    RUN_COMPLETED,
    RUN_FAILED,
    STEP_APPROVED,
    STEP_AWAITING,
    STEP_EXPIRED,
    STEP_FAILED,
    STEP_PENDING,
    STEP_RUNNING,
    STEP_SUCCEEDED,
)
from agents_pkg.planner import parse_plan
from agents_pkg.views import approval_expired, run_row_view, run_status
from repositories.agents import STEP_FINAL, agent_runs, loads
from repositories.jobs import jobs as job_repo
from repositories.reviews import reviews

from log import get_logger

_logger = get_logger(__name__)


def tick() -> dict:
    """worker 的推进节拍：把所有还没结束的运行往前推一格。"""
    stats = {"runs": 0, "advanced": 0, "awaiting": 0, "completed": 0,
             "failed": 0, "errors": 0}
    for run in agent_runs.active():
        stats["runs"] += 1
        try:
            for key, value in _tick_run(run).items():
                stats[key] += value
        except Exception as exc:                 # 单运行顶层，不能阻断其他运行推进
            stats["errors"] += 1
            _record_error(run, exc)
    return stats


def _tick_run(run) -> dict:
    out = {"advanced": 0, "awaiting": 0, "completed": 0, "failed": 0}
    run = agent_runs.get(run["id"])
    if run is None or run["cancelled"] or run["finished_at"]:
        return out
    steps = agent_runs.steps(run["id"])

    if not steps:
        if run["paused"]:
            return out
        job = job_repo.get(run["plan_job_id"]) if run["plan_job_id"] else None
        if job is None or job["project_id"] != run["project_id"]:
            out["failed"] += int(_fail_run(
                run, "plan_missing", "算计划的那条作业已经不在了（可能随项目删除）；这一步无法继续"))
            return out
        if job["status"] in JOB_TERMINAL_FAILED:
            out["failed"] += int(_fail_run(run, job["error_code"] or "plan_failed",
                                           job["error_message"] or "算计划失败"))
            return out
        if job["status"] != "succeeded":
            return out
        _ingest_plan(run, job)
        steps = agent_runs.steps(run["id"])
        if not steps:
            latest = agent_runs.get(run["id"])
            if latest and latest["plan_status"] == "failed":
                out["failed"] += 1
            return out

    # 暂停只拦住执行，审批时钟仍然走。
    for step in steps:
        if step["status"] in (STEP_AWAITING, STEP_APPROVED) and approval_expired(step):
            with transaction():
                if _expire_step(step):
                    out["advanced"] += 1

    if run["paused"] or run["cancelled"]:
        return out

    for _ in range(MAX_STEPS_PER_TICK):
        steps = agent_runs.steps(run["id"])
        current = next((s for s in steps if s["status"] not in STEP_FINAL), None)
        if current is None:
            with transaction():
                active = _active_run(run["id"])
                if active is None:
                    return out
                status = run_status(active, steps)
                if status in (RUN_COMPLETED, RUN_FAILED):
                    agent_runs.finish(run["id"])
                    agent_runs.add_event(
                        "run_completed" if status == RUN_COMPLETED else "run_failed",
                        run_id=run["id"], payload={"status": status})
                    out["completed" if status == RUN_COMPLETED else "failed"] += 1
            return out
        moved = _advance(run, current)
        if not moved:
            if current["status"] in (STEP_PENDING, STEP_AWAITING):
                latest = agent_runs.step(current["id"])
                if latest and latest["status"] == STEP_AWAITING:
                    out["awaiting"] += 1
            return out
        out["advanced"] += 1
    return out


def _active_run(run_id: int):
    run = agent_runs.get(run_id)
    return run if run and not (run["paused"] or run["cancelled"] or run["finished_at"]) else None


def _expire_step(step) -> bool:
    if agent_runs.update_step(step["id"], {
        "status": STEP_EXPIRED, "error_code": "approval_expired",
        "error_message": "审批有效期已过，这一步未执行，请核对后重新发起运行",
    }, expected=step["status"]) is None:
        return False
    agent_runs.add_event("step_expired", run_id=step["run_id"], step_id=step["id"],
                         payload={"seq": step["seq"], "expires_at": step["approval_expires_at"]})
    return True


def _advance_approval(run, step) -> bool:
    """在同一写事务中核对当前参数、截止时间、签字结论并记录状态变化。"""
    status = step["status"]
    if status == STEP_PENDING:
        expires = (datetime.now() + timedelta(seconds=run["approval_valid_seconds"])
                   ).strftime("%Y-%m-%d %H:%M:%S")
        if agent_runs.update_step(step["id"], {
            "status": STEP_AWAITING,
            "approval_expires_at": expires,
        }, expected=status) is None:
            return False
        agent_runs.add_event(
            "approval_requested",
            run_id=run["id"],
            step_id=step["id"],
            payload={
                "seq": step["seq"],
                "tool_code": step["tool_code"],
                "args_hash": step["args_hash"],
                "risk": step["risk"],
                "expires_at": expires,
                "target_kind": reviews.AGENT_ACTION,
                "target_id": step["id"],
            },
        )
        return False

    if status == STEP_AWAITING:
        decision = _approval_decision(step)
        if decision is None:
            return False
        if decision == "approved":
            if agent_runs.update_step(step["id"], {"status": STEP_APPROVED}, expected=status) is None:
                return False
            agent_runs.add_event(
                "approval_granted",
                run_id=run["id"],
                step_id=step["id"],
                payload={"seq": step["seq"]},
            )
            return True
        if agent_runs.update_step(step["id"], {
            "status": STEP_FAILED,
            "error_code": f"approval_{decision}",
            "error_message": (
                "这一步被驳回；参数若已改动请重新发起运行"
                "（指纹变了旧批准自然失效）"
                if decision == "rejected" else
                "这一步被退回；平台不自动改参数重提，请人工处理或重新发起"
            ),
        }, expected=status) is None:
            return False
        agent_runs.add_event(
            "approval_rejected",
            run_id=run["id"],
            step_id=step["id"],
            payload={"seq": step["seq"], "decision": decision},
        )
        return True
    return False


def _advance(run, step) -> bool:
    """推进一步。返回 True 表示这一步的状态确实变了（可以继续往后看）。"""
    status = step["status"]

    if status == STEP_AWAITING or (status == STEP_PENDING and step["risk"] != "read"):
        # 绝大多数待批项无新签字，避免每一拍都抢写锁。
        if status == STEP_AWAITING and "decision" in step.keys() and not step["decision"]:
            return False
        with transaction():
            active = _active_run(run["id"])
            current = agent_runs.step(step["id"])
            if active is None or not current or current["status"] != status:
                return False
            if approval_expired(current):
                return _expire_step(current)
            return _advance_approval(active, current)

    if status in (STEP_PENDING, STEP_APPROVED):
        return _execute(run, step)

    if status == STEP_RUNNING:
        if not step["job_id"]:
            if not agent_runs.fail_lost_step(step["id"]):
                return False
            agent_runs.add_event(
                "step_failed",
                run_id=run["id"],
                step_id=step["id"],
                payload={"seq": step["seq"], "code": "lost"},
            )
            return True
        job = job_repo.get(step["job_id"])
        if job is None or job["project_id"] != run["project_id"]:
            return _finish_job_step(run, step, "job_missing", "关联的作业已不在当前项目中")
        if job["status"] in JOB_TERMINAL_FAILED:
            return _finish_job_step(run, step, job["error_code"] or "job_failed",
                                    job["error_message"] or "作业失败")
        if job["status"] != "succeeded":
            return False
        return _verify_and_succeed(run, step, job)
    return False


def _approval_decision(step) -> str | None:
    """读审核中心那一条：'approved' / 'rejected' / 'returned' / None。"""
    rows = reviews.signs(reviews.AGENT_ACTION, int(step["id"]), step["args_hash"])
    rows = [r for r in rows if r["anchor"] == reviews.AGENT_ACTION_ANCHOR]
    if not rows:
        return None
    return rows[-1]["decision"]


def _execute(run, step) -> bool:
    """调工具，把结果落成步骤状态。"""
    authorized = step["status"] == STEP_APPROVED
    ctx = {
        "run_id": int(run["id"]),
        "seq": int(step["seq"]),
        "project_id": int(run["project_id"]),
        "episode_id": run["episode_id"],
        "actor_id": run["created_by"],
        "cloud_confirmed": authorized,
    }
    args = loads(step["args_json"], {})
    token = uuid4().hex
    step_id = step["id"]
    with transaction():
        # 批准与实际领取可能分属不同节拍，暂停恢复后也要遵守原截止时间。
        if authorized and step["approval_expires_at"] and approval_expired(step):
            return _expire_step(step)
        if not agent_runs.claim_step(step_id, step["status"], token, WORKER_LEASE_SECONDS):
            return False
        agent_runs.add_event("step_started", run_id=run["id"], step_id=step_id,
                             payload={"seq": step["seq"], "tool_code": step["tool_code"],
                                      "risk": step["risk"]})

    def renew():
        return agent_runs.renew_step(step_id, token, WORKER_LEASE_SECONDS)

    with heartbeat(max(0.1, WORKER_LEASE_SECONDS / 3), renew):
        payload = {"seq": step["seq"]}
        patch: dict[str, object]
        try:
            result = agent_tools.execute(step["tool_code"], args, ctx)
        except (agent_tools.ToolUnknown, agent_tools.ToolArgsInvalid) as exc:
            patch = {"status": STEP_FAILED, "error_code": "tool_rejected", "error_message": str(exc)}
            event = "tool_rejected"
            payload["reason"] = str(exc)
        except agent_tools.ToolExecutionError as exc:
            patch = {"status": STEP_FAILED, "error_code": exc.code, "error_message": str(exc)}
            event = "step_failed"
            payload["code"] = exc.code
        except Exception as exc:  # 工具插件边界
            _logger.error("agent_step_failed run=%s step=%s error=%s", run["id"], step_id, type(exc).__name__)
            patch = {"status": STEP_FAILED, "error_code": "internal",
                     "error_message": f"{type(exc).__name__}：内部错误，详情看 worker 日志"}
            event = "step_failed"
            payload["code"] = "internal"
        else:
            if result.get("job_id"):
                patch = {"status": STEP_RUNNING, "job_id": int(result["job_id"]), "result_json": result}
                event = "job_submitted"
                payload["job_id"] = patch["job_id"]
            else:
                patch = {"status": STEP_SUCCEEDED, "result_json": result}
                event = "step_succeeded"
                payload["tool_code"] = step["tool_code"]
        with transaction():
            if agent_runs.update_step(step_id, patch, expected=STEP_RUNNING, token=token) is None:
                return False
            agent_runs.add_event(event, run_id=run["id"], step_id=step_id, payload=payload)
    return True


def _finish_job_step(run, step, code: str = "", message: str = "", *,
                     result: dict | None = None) -> bool:
    """多 worker 可能同时读到作业终态，只由实际更新步骤的 worker 写入事件。"""
    payload = {"seq": step["seq"], "job_id": step["job_id"]}
    if result is None:
        event = "step_failed"
        patch: dict = {"status": STEP_FAILED, "error_code": code, "error_message": message}
        payload["code"] = code
    else:
        event = "step_succeeded"
        patch = {"status": STEP_SUCCEEDED, "result_json": result}
        payload["bytes"] = result["bytes"]
    with transaction():
        if _active_run(run["id"]) is None:
            return False
        if agent_runs.update_step(step["id"], patch, expected=step["status"]) is None:
            return False
        agent_runs.add_event(event, run_id=run["id"], step_id=step["id"], payload=payload)
    return True


def _verify_and_succeed(run, step, job) -> bool:
    """以真实业务状态与产物为准，不以 Agent 自述为准。"""
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    if path is None:
        return _finish_job_step(run, step, "artifact_missing",
                                "作业显示成功，但产物清单里读不到文件；"
                                "按失败处理，不拿一个空结果往下走")
    result = loads(step["result_json"], {})
    result.update({
        "verified": True,
        "artifact": jobfiles.relative(path),
        "bytes": path.stat().st_size,
    })
    return _finish_job_step(run, step, result=result)


def _ingest_plan(run, job) -> None:
    """计划作业成功 → 解析 → 落步骤。"""
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    if path is None:
        _fail_run(run, "artifact_missing", "计划作业成功但产物读不到，无法得到步骤")
        return
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _fail_run(run, "artifact_unreadable", f"读计划失败：{type(exc).__name__}")
        return
    try:
        steps = parse_plan(text)
    except AgentInvalid as exc:
        _fail_run(run, "plan_unparsable", str(exc))
        return
    # 解析文件在锁外。计划、所有步骤和事件同时可见，取消或另一 worker 抢先则放弃。
    with transaction():
        if _active_run(run["id"]) is None or agent_runs.steps(run["id"]):
            return
        agent_runs.set_plan(run["id"], steps)
        agent_runs.set_plan_status(run["id"], "ready")
        snapshot = loads(run["model_snapshot_json"], {})
        for item in steps:
            agent_runs.add_step(
                run["id"],
                item["seq"],
                tool_code=item["tool"],
                args=item["args"],
                args_hash=item["args_hash"],
                risk=item["risk"],
                status=STEP_PENDING,
            )
        agent_runs.add_event(
            "plan_ready",
            run_id=run["id"],
            payload={
                "steps": len(steps),
                "tools": [s["tool"] for s in steps],
                "route": f"{snapshot.get('backend')}/{snapshot.get('provider')}/"
                         f"{snapshot.get('model')}",
            },
        )


def _mark_plan_failed(run) -> None:
    agent_runs.set_plan_status(run["id"], "failed")


def _fail_run(run, code: str, message: str) -> bool:
    with transaction():
        if _active_run(run["id"]) is None or agent_runs.steps(run["id"]):
            return False
        _mark_plan_failed(run)
        agent_runs.cancel_open_steps(run["id"])
        agent_runs.finish(run["id"])
        agent_runs.add_event(
            "run_failed",
            run_id=run["id"],
            payload={"code": code, "message": message[:300]},
        )
        return True


def _record_error(run, exc: Exception) -> None:
    _logger.error("agent_tick_failed run=%s error=%s", run["id"], type(exc).__name__)
    try:
        agent_runs.add_event(
            "preflight_warning",
            run_id=run["id"],
            payload={"code": "tick_error", "message": f"{type(exc).__name__}"[:200]},
        )
    except Exception as record_exc:             # 最后一道错误记录边界
        _logger.error("agent_error_record_failed error=%s", type(record_exc).__name__)


def pause(run_id: int, user) -> dict:
    return _will(run_id, user, paused=True, event="run_paused")


def resume(run_id: int, user) -> dict:
    return _will(run_id, user, paused=False, event="run_resumed")


def cancel(run_id: int, user, reason: str = "") -> dict:
    return _will(run_id, user, cancelled=True, event="run_cancelled", reason=reason)


def _will(run_id: int, user, *, paused: bool | None = None,
          cancelled: bool | None = None, event: str, reason: str = "") -> dict:
    """外生意愿的三合一入口。"""
    import access

    with transaction():
        run = agent_runs.get(run_id)
        if run is None:
            raise AgentNotFound(f"没有这条运行：#{run_id}")
        access.ensure(user, int(run["project_id"]), "write")
        steps = agent_runs.steps(run_id)
        if run["cancelled"] and cancelled:
            return {"run": run_row_view(run, steps)}
        if run["cancelled"]:
            raise AgentConflict("这条运行已经取消，不能再暂停或恢复")
        if run["finished_at"] or run_status(run, steps) in (RUN_COMPLETED, RUN_FAILED):
            raise AgentConflict("这条运行已结束，请刷新后查看结果")
        if paused is not None and bool(run["paused"]) == paused:
            return {"run": run_row_view(run, steps)}
        updated = agent_runs.set_will(run_id, paused=paused, cancelled=cancelled,
                                      reason=reason)
        payload: dict = {"reason": reason}
        if cancelled:
            payload["voided_steps"] = agent_runs.cancel_open_steps(run_id)
            steps = agent_runs.steps(run_id)
        agent_runs.add_event(event, run_id=run_id, actor_id=user["id"], payload=payload)
        return {"run": run_row_view(updated, steps)}
