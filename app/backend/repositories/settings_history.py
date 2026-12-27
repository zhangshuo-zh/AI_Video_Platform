"""系统设置的操作回执。只记录已完成的设置动作，模型和 Worker 使用原有记录。"""

from __future__ import annotations

import re
import sqlite3

from db import get_conn
from log import get_logger

ACTIONS = {
    "user_create": "创建账号",
    "user_disable": "停用账号",
    "user_enable": "启用账号",
    "user_edit": "更新显示名",
    "user_roles": "调整账号角色",
    "user_password": "重置临时口令",
    "user_delete": "删除账号",
    "user_transfer": "移交并删除账号",
    "user_cascade": "删除账号及项目",
    "role_permissions": "保存角色权限",
    "path_set": "保存本地路径",
    "path_clear": "清除本地路径",
    "secret_set": "保存供应商密钥",
    "secret_clear": "移除供应商密钥",
    "snapshot_create": "创建数据库快照",
    "snapshot_verify": "备份校验通过",
    "snapshot_invalid": "备份校验未通过",
    "gc": "执行废片清理",
}
CONFIG = {
    "provider_slot": "默认通道",
    "model_registration": "模型登记",
    "model_policy": "调用策略",
    "worker_limit": "并发设置",
    "worker_daemon": "Worker 守护",
}


def note(actor: int, action: str, target: str) -> None:
    """调用处只传编号、固定变量名或系统生成的备份标识。日志失败不诱导重复提交。"""
    if action not in ACTIONS:
        raise ValueError("未登记的设置动作")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", target):
        target = "-"
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO settings_event(actor,action,target) VALUES(?,?,?)",
                (actor, action, target),
            )
    except sqlite3.Error as exc:
        get_logger(__name__).warning(
            "settings_event_failed action=%s error=%s", action, type(exc).__name__
        )


def page(source: str, before: int | None, show_members: bool, limit: int = 20) -> dict:
    """两本独立的历史按各自主键翻页，避免跨来源时间戳碰撞。绝不发送原始载荷。"""
    cursor = before or 2**63 - 1
    with get_conn() as conn:
        if source == "config":
            rows = conn.execute(
                """SELECT id,created_at,created_by AS actor,action,subject,subject_key
                   FROM config_change_log WHERE id < ? ORDER BY id DESC LIMIT ?""",
                (cursor, limit + 1),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id,created_at,actor,action,target FROM settings_event
                   WHERE id < ? AND (? OR (action NOT LIKE 'user_%' AND action NOT LIKE 'role_%'))
                   ORDER BY id DESC LIMIT ?""",
                (cursor, show_members, limit + 1),
            ).fetchall()
    items = []
    for row in rows[:limit]:
        action = row["action"]
        if source == "config":
            subject = row["subject"]
            label = ("删除" if action == "delete" else "更新") + CONFIG.get(subject, "配置")
            target = row["subject_key"]
            if not re.fullmatch(r"[A-Za-z0-9_./:-]{1,150}", target) or "sk-" in target.lower():
                target = "配置项"
            category = "worker" if subject.startswith("worker") else "model"
        else:
            label = ACTIONS.get(action, "设置变更")
            category = action.split("_")[0]
            target = row["target"]
        items.append(
            dict(
                id=row["id"],
                created_at=row["created_at"],
                action=action,
                label=label,
                target=target,
                category=category,
                actor=row["actor"] if show_members else None,
            )
        )
    return {
        "items": items,
        "next_before_id": items[-1]["id"] if len(rows) > limit else None,
        "members_visible": show_members,
    }
