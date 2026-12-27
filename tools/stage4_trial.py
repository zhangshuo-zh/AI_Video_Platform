"""第四期同素材人工对照。仅处理输入清单和记录，不打开浏览器或生产数据库。"""
from __future__ import annotations

import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
from statistics import median

TASK = "雨夜旧码头-十镜换四镜-v1"
REPAIRS = (6, 7, 8, 10)
GOALS = {
    "actions": ("有效操作", .30), "switches": ("跨模块", .40),
    "choice_s": ("选片秒", .30), "locate_s": ("定位返工秒", .40),
    "active_s": ("人工秒", None), "restore_actions": ("恢复步数", None),
    "first_usable": ("首轮人工可用镜数", None), "false_alerts": ("误报数", None),
}
CRITICAL = ["lost_drafts", "wrong_files", "silent_signatures", "unexpected_submissions"]
EXTRA = ["blind_same", "blind_pairs", "finished_s", "render_wait_s"]
COUNT = {"actions", "switches", "restore_actions", "first_usable", "false_alerts", "blind_same", "blind_pairs", *CRITICAL}


def sources(root):
    for i in range(1, 11):
        yield f"原片-{i:02}", root / f"production-tour-20261216/media/{i:02}.mp4"
    for i in REPAIRS:
        yield f"修订-{i:02}", root / f"rain-repair-20261216/selects/{i:02}.mp4"


def manifest(root):
    result = {}
    for label, path in sources(root):
        with path.open("rb") as reader:
            result[label] = hashlib.file_digest(reader, "sha256").hexdigest()
    return result


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        f.write(value)


def prepare(args):
    fields = {k: None for k in [*GOALS, *CRITICAL, *EXTRA]}
    context = {"operator": "", "machine": "", "browser": "", "viewport": "", "task": TASK}
    rows = [{"round": i, "version": v, "complete": False, **fields}
            for i in range(1, args.rounds + 1)
            for v in (("base", "candidate") if i % 2 else ("candidate", "base"))]
    output = {"schema": 1, "rounds": args.rounds, "context": context, "materials": manifest(args.materials), "rows": rows}
    write_new(args.file, json.dumps(output, ensure_ascii=False, indent=2) + "\n")


def numeric(x):
    try:
        return type(x) in (int, float) and math.isfinite(x) and x >= 0
    except OverflowError:
        return False


def report(args):
    records = json.loads(args.file.read_text(encoding="utf-8"))
    if not isinstance(records, dict) or not isinstance(records.get("rows"), list):
        raise ValueError("无效的人工对照记录")
    context = records.get("context")
    if (type(records.get("schema")) is not int or records["schema"] != 1
            or records.get("materials") != manifest(args.materials)):
        raise ValueError("输入素材或记录版本不一致，须重新采集")
    if not isinstance(context, dict) or context.get("task") != TASK:
        raise ValueError("任务与十镜换四镜对照不一致")
    if not all(isinstance(context.get(k), str) and context[k].strip()
               for k in ("operator", "machine", "browser", "viewport")):
        raise ValueError("请明确操作者代号、机器、浏览器、窗口和任务")
    # 旧版 schema 1 未保存计划轮数，仍按至少三轮和记录中的最大轮次核验。
    planned = records.get("rounds", 3)
    if type(planned) is not int or planned < 3:
        raise ValueError("计划轮次须为至少三轮的整数")
    pairs = defaultdict(dict)
    incomplete = set()
    failures, gaps = [], []
    for raw in records["rows"]:
        if not isinstance(raw, dict):
            raise ValueError("无效的轮次记录")
        r = raw.copy()
        i, version = r.get("round"), r.get("version")
        if type(i) is not int or i < 1 or version not in ("base", "candidate") or version in pairs[i]:
            raise ValueError("无效或重复轮次")
        for k in [*GOALS, *CRITICAL, *EXTRA]:
            x = r.get(k)
            if x is not None and (not numeric(x) or (k in COUNT and type(x) is not int)):
                raise ValueError(f"第 {i} 轮 {version} 的 {k} 无效")
        if numeric(r.get("first_usable")) and r["first_usable"] > 10:
            raise ValueError("首轮可用镜数超过样本")
        if numeric(r.get("blind_same")) and numeric(r.get("blind_pairs")) and r["blind_same"] > r["blind_pairs"]:
            raise ValueError("盲看复选数超过样本")
        r["minutes_per_minute"] = r["active_s"]/r["finished_s"] if numeric(r.get("active_s")) and r.get("finished_s") else None
        r["agreement"] = r["blind_same"]/r["blind_pairs"] if numeric(r.get("blind_same")) and r.get("blind_pairs") else None
        pairs[i][version] = r
        missing = [k for k in [*GOALS, *CRITICAL, *EXTRA, "minutes_per_minute", "agreement"] if not numeric(r.get(k))]
        if missing:
            incomplete.add(i)
            gaps.append(f"第 {i} 轮 {version} 缺少 " + "、".join(missing))
        for key in CRITICAL:
            if r.get(key):
                failures.append(f"第 {i} 轮 {version} 出现 {key} × {r[key]}")
        if version == "candidate" and numeric(r.get("restore_actions")) and r["restore_actions"] > 3:
            failures.append(f"第 {i} 轮恢复超过 3 步")
    expected = max(planned, getattr(args, "rounds", 3), max(pairs, default=0))
    if len(pairs) != expected:
        gaps.append(f"缺少 {expected-len(pairs)} 整轮记录，请核对轮次")
    ready = []
    for i, pair in pairs.items():
        if i in incomplete or len(pair) != 2 or not all(r.get("complete") is True for r in pair.values()):
            gaps.append(f"第 {i} 轮未配对完成，不计入中位数")
        else:
            ready.append((pair["base"], pair["candidate"]))
    if len(ready) < 3:
        gaps.append("有效配对不足三轮")
    lines = ["# 第四期同工序人工对照", "", " · ".join(map(str, context.values())), "",
             f"完整配对 {len(ready)} / {expected} 轮。每项仅统计两侧均完成、字段齐全且分母有效的配对。变化按两组中位数计算。", "",
             "| 指标 | 配对 | 原版 | 候选 | 降幅 | 建议目标 |", "|---|---:|---:|---:|---:|---:|"]
    metrics = {**GOALS, "minutes_per_minute": ("人工分钟 / 成片分钟", None),
               "agreement": ("盲看复选一致比例", None), "render_wait_s": ("渲染等待秒", None)}
    # 按登记的小数比较阈值，避免刚好下降 30% 时因浮点误差被判未达。
    medians = {}
    if ready:
        base, candidate = zip(*ready, strict=True)
        for key, (name, goal) in metrics.items():
            medians[key] = tuple(median(Decimal(str(row[key])) for row in side) for side in (base, candidate))
            if goal and not medians[key][0]:
                gaps.append(name + " 原版分母为零，不判断降幅")
    for key, (name, goal) in metrics.items():
        if not ready:
            lines.append(f"| {name} | 0 | — | — | — | 待采集 |")
            continue
        a, b = medians[key]
        delta = (a-b)/a if a and goal else None
        change = f"{delta:.1%}" if delta is not None else "—"
        goal_text = "仅记录"
        if goal:
            if delta is None:
                goal_text = "不可判定"
            elif len(ready) < 3:
                goal_text = "待补齐配对"
            elif delta < Decimal(str(goal)):
                goal_text = f"≥ {goal:.0%} 未达"
                failures.append(name + " 降幅未达建议目标")
            else:
                goal_text = f"≥ {goal:.0%} 达到" if not gaps else "待补齐配对"
        lines.append(f"| {name} | {len(ready)} | {a:.3f} | {b:.3f} | {change} | {goal_text} |")
    if failures:
        lines.insert(2, "本次登记存在异常或未达建议目标。")
    elif gaps:
        lines.insert(2, "本次登记有缺项，不能判定达标。")
    lines.extend(["", "## 异常与缺项", ""])
    lines.extend("- " + text for text in (failures+gaps or ["本次登记未发现缺项或超限，仍须单独验收产品功能。"]))
    write_new(args.output, "\n".join(lines) + "\n")
    return 1 if failures else 2 if gaps else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "report"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--materials", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        if args.rounds < 3:
            parser.error("至少三轮")
        prepare(args)
        return 0
    if not args.output:
        parser.error("报告须指定新输出路径")
    return report(args)


if __name__ == "__main__":
    raise SystemExit(main())
