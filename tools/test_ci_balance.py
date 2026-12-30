"""只读回放 6 次成功首轮的作业时长，并验证工作流仅重排了指定的完整步骤。"""

import hashlib
import re
import unittest
from pathlib import Path
from statistics import median

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/tests.yml"
# d0253640 上 tests.yml 的原文件 SHA-256。还原分组后逐字核验，离线副本无需 Git 或 YAML 依赖。
BASE_SHA256 = "9c9e75c3d8f6d756257c17633955137335ed548f5b5631e5246d05c3adedc5b9"

# GitHub main push 的 attempt 1，按 completed_at - started_at 计秒。
RUNS = (522, 525, 527, 531, 532, 533)
JOBS = {
    "backend": (543, 540, 531, 537, 416, 546),
    "platform": (705, 772, 770, 735, 716, 670),
    "pipeline": (806, 776, 738, 816, 769, 699),
    "writing": (695, 627, 658, 750, 658, 782),
    "storyboard": (645, 736, 658, 778, 703, 774),
    "workbench": (727, 722, 717, 704, 576, 613),
    "review": (588, 742, 588, 695, 567, 605),
    "desktop": (633, 750, 729, 651, 581, 840),
    "interaction": (581, 709, 664, 704, 651, 685),
    "media": (629, 493, 551, 599, 485, 588),
}
# 原组、组内原序号（仅数独立的 - name 块，从 0 起）、新组、步骤名、各轮步骤秒数。
MOVES = (
    ("platform", 21, "pipeline", "真浏览器验收（产线／生成／工作台）", (53, 62, 59, 57, 53, 51)),
    ("pipeline", 0, "review", "分镜写入、真实截帧与音频定位（空库）", (298, 279, 269, 304, 282, 259)),
    ("pipeline", 2, "desktop", "费用、作业恢复与平台布局（空库）", (232, 228, 215, 239, 221, 211)),
    ("writing", 2, "storyboard", "原稿、版本与改编（空库，含故障注入）", (276, 253, 251, 302, 252, 317)),
    ("storyboard", 0, "pipeline", "剧本、原章定位与拆镜（空库，含故障注入）", (280, 319, 292, 357, 317, 354)),
    ("review", 3, "writing", "声画同步、预览与合成（空库，含故障注入）", (240, 296, 236, 286, 229, 242)),
    ("desktop", 1, "media", "交付检查、规格和历史（空库，含故障注入）", (250, 288, 279, 262, 245, 289)),
    ("media", 6, "backend", "模块导航、队列与运行监控", (153, 126, 140, 145, 122, 146)),
)


def restore_baseline(text):
    # 仅接受本次格式。头部、原有前置步骤、汇总、注释、参数和 shell 均保留原文。
    blocks = text.split("\n\n")
    sections = {"header": []}
    current = "header"
    for block in blocks:
        job = re.search(r"^  (\w+):$", block, re.M)
        if job:
            current = job.group(1)
            if current in sections:
                raise ValueError(current)
            sections[current] = []
        sections[current].append(block)
    removed = []
    for source, index, target, name, _ in MOVES:
        step, = [b for b in sections[target] if f"      - name: {name}\n" in b]
        sections[target].remove(step)
        removed.append((source, index, step))
    for source, index, step in sorted(removed):
        steps = sections[source]
        positions = [i for i, b in enumerate(steps) if "      - name: " in b]
        steps.insert((positions + [len(steps)])[index], step)
    return "\n\n".join(b for section in sections.values() for b in section)


def replay(index):
    # 保持每组安装、缓存、收尾和步骤间隙实测开销不变。未模拟排队、汇总或新 runner 差异。
    jobs = {name: times[index] for name, times in JOBS.items()}
    before = max(jobs.values())
    total = sum(jobs.values())
    for source, _, target, _, times in MOVES:
        jobs[source] -= times[index]
        jobs[target] += times[index]
    return before, max(jobs.values()), total, sum(jobs.values())


class Balance(unittest.TestCase):
    def test_only_complete_steps_moved(self):
        original = restore_baseline(WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(), BASE_SHA256)

    def test_longest_job_replay(self):
        rows = [replay(i) for i in range(len(RUNS))]
        for number, (old, new, total, replayed) in zip(RUNS, rows):
            with self.subTest(run=number):
                self.assertEqual(total, replayed)
                self.assertLess(new, old)
                print(f"#{number} 最长作业实测 {old}s，原耗时重排回放 {new}s")
        self.assertEqual(median(row[0] for row in rows), 791)
        self.assertEqual(median(row[1] for row in rows), 726)


if __name__ == "__main__":
    unittest.main()
