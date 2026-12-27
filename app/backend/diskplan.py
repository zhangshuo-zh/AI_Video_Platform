"""盘余估算：把「这一集还差多少磁盘」从一条拍出来的阈值变成能复核的算式。

为什么要新加这一层：`DISK_MIN_FREE_GB = 5` 从写下来那天起就是拍的（《发布基线》§3
一直挂着这条开口）。它有两个说不清的地方：**5 GB 是按什么算的**，以及
**这一集到底要多少**——3 镜的一集与 60 镜的一集共用同一句话，而占用差两个数量级。

这一层不新造事实，只做三件事：

1. 从**这个项目自己已经成功的那些作业**分别量出三种典型大小：一条镜头视频、
   一张关键帧、一次成片产物。取样时把「成片作业」排除在镜头样本之外——
   成片的 capability 也是 video（provider 是 ffmpeg），混进来会把每镜平均抬高一到两个数量级。
2. 按「还差几镜 × 每镜平均（＋关键帧平均）＋一次成片的平均」算出需要量，
   乘一个写明的余量系数，与 `jobfiles.volume_usage()` 那**同一个**盘余读数放在一起。
3. 一个样本都没有就不给估算，只按固定提醒线说话，并把"为什么只能这样"写在同一句里——
   不拿别的项目、别的机器或文档里的数字顶。

`DISK_MIN_FREE_GB` 保留为地板（新库、空样本、还没跑过任何作业时只能靠它）。
预检（生成前与合成前）、产线发起检查与统计面板都读这里，不各写一份算式：
两处各算一次，迟早一处说够、一处说不够。
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

import jobfiles
import managed_storage as fs
from config import DISK_MIN_FREE_GB
from db import transaction
from repositories.jobs import jobs as job_repo

# 样本条数上限：估算要的是"这个项目的典型大小"，取最近几条就够，
# 不必为了一次页面打开把整个项目的产物都 stat 一遍。
SAMPLE_LIMIT = 20
# 余量系数：产物之外还有日志、临时分片与一次失败的半成品；留出 1.25 倍并把系数写出来。
SAFETY_RATIO = 1.25

MB = 1024 ** 2


def _avg(sizes: Sequence[int]) -> int:
    return round(sum(sizes) / len(sizes)) if sizes else 0


def estimate(*, shots_missing: int, shot_video: Sequence[int], keyframe: Sequence[int] = (),
             compose: Sequence[int] = (), free_bytes: int | None = None,
             min_free_gb: int = DISK_MIN_FREE_GB) -> dict:
    """三种典型大小 → 这一集还需要多少磁盘。`*_sizes` 都是**每条作业的总字节**。"""
    per = {"shot_video": {"samples": len(shot_video), "avg_bytes": _avg(shot_video)},
           "keyframe": {"samples": len(keyframe), "avg_bytes": _avg(keyframe)},
           "compose": {"samples": len(compose), "avg_bytes": _avg(compose)}}
    per = {k: v for k, v in per.items() if v["samples"]}
    missing = max(0, int(shots_missing))
    need = 0
    basis = []
    for key, item in per.items():
        if key == "compose":
            need += item["avg_bytes"]
            basis.append(f"成片平均 {item['avg_bytes'] / MB:.1f} MB（{item['samples']} 条样本）")
        else:
            need += item["avg_bytes"] * missing
            label = "每镜视频" if key == "shot_video" else "每张关键帧"
            basis.append(f"{label}平均 {item['avg_bytes'] / MB:.1f} MB×{missing}"
                         f"（{item['samples']} 条样本）")
    need = round(need * SAFETY_RATIO) if per else 0
    floor_bytes = int(min_free_gb) * 1024 ** 3
    shortfall = (max(0, max(need, floor_bytes) - free_bytes)
                 if free_bytes is not None else None)
    return {"shots_missing": missing, "per": per,
            "estimated_need_bytes": need, "safety_ratio": SAFETY_RATIO,
            "free_bytes": free_bytes, "floor_bytes": floor_bytes,
            "min_free_gb": int(min_free_gb),
            "basis": "；".join(basis) if basis else
                     f"没有可参照的产物，只按固定提醒线 {min_free_gb} GB 判",
            "shortfall_bytes": shortfall,
            "has_sample": bool(per)}


def sentence(est: dict) -> str:
    """预检、发起检查与界面共用那一句人话。"""
    if est["free_bytes"] is None:
        return "读不到作业目录所在盘的余量，发起前自己确认一下空间"
    free_gb = est["free_bytes"] / 1024 ** 3
    if not est["has_sample"]:
        if est["free_bytes"] < est["floor_bytes"]:
            return (f"作业目录只剩 {free_gb:.1f} GB，低于提醒线 {est['min_free_gb']} GB"
                    f"（{est['basis']}）")
        return f"作业目录剩 {free_gb:.1f} GB（{est['basis']}）"
    need_gb = est["estimated_need_bytes"] / 1024 ** 3
    tail = ("｜已经贴到提醒线以下"
            if est["free_bytes"] < est["floor_bytes"] else "")
    # 「还差 0 镜」不是人话：合成那一步要量的只有成片产物那一档的空间，
    # 没有待生成的镜头时就不要提镜数（提了反而像"这集还差 0 镜就能出片"的判断）。
    head = (f"还差 {est['shots_missing']} 镜，" if est["shots_missing"]
            else "只算一次成片产物，")
    return (f"{head}按本项目产物实测平均预计还要约 {need_gb:.2f} GB"
            f"（含 {est['safety_ratio']} 倍余量）；作业目录剩 {free_gb:.1f} GB"
            f"{tail}｜{est['basis']}")


def disk_readout(project_id: int, *, shots_missing: int,
                 capability: str = "video") -> dict:
    """这一集还要多少磁盘。样本只取**本项目**自己的成功作业，分三种典型大小。

    为什么住在这一层：三个调用点（生成前预检、合成前预检、产线发起检查，
    以及统计面板）说的必须是同一句话。"成片作业不能混进每镜平均"这类口径
    收在仓储的 `recent_result_paths()` 里，这里只负责汇字节数与出那句人话。
    """
    sizes: dict[str, list[int]] = {"shot_video": [], "keyframe": [], "compose": []}
    samples = (
        ("shot_video", job_repo.recent_result_paths(
            project_id, capability=capability, shot_bound=True,
            exclude_provider="ffmpeg")),
        ("keyframe", job_repo.recent_result_paths(
            project_id, capability="image", shot_bound=True)),
        ("compose", job_repo.recent_result_paths(
            project_id, capability="video", shot_bound=False, provider="ffmpeg")))
    for kind, rows in samples:
        for raw in rows:
            total = 0
            for art in jobfiles.artifacts(raw):
                if art.get("exists") and art.get("size"):
                    total += int(art["size"])
            if total:
                sizes[kind].append(total)
    usage = jobfiles.volume_usage()
    est = estimate(shots_missing=shots_missing,
                   shot_video=sizes["shot_video"], keyframe=sizes["keyframe"],
                   compose=sizes["compose"], free_bytes=usage.free if usage else None)
    est["sentence"] = sentence(est)
    return est


@contextmanager
def _open_job_directory(relative: Path) -> Iterator[int]:
    """逐段打开内部生成的相对目录，目录被替换为软链接时跳过。"""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(jobfiles.JOBS_DIR, flags)
    try:
        for part in relative.parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _job_files(relative: Path) -> Iterator[tuple[Path, os.stat_result]]:
    """迭代扫描常规文件，每次只打开一个目录，不跟随软链接。"""
    pending = [relative]
    while pending:
        directory = pending.pop()
        try:
            with _open_job_directory(directory) as fd, os.scandir(fd) as entries:
                for entry in entries:
                    path = directory / entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(path)
                        elif entry.is_file(follow_symlinks=False):
                            info = entry.stat(follow_symlinks=False)
                            if stat.S_ISREG(info.st_mode):
                                yield path, info
                    except OSError:
                        continue
        except OSError:
            continue


def cache_usage() -> dict[str, int]:
    """一次扫盘得到逻辑字节总量及 GC 摘要，无需构造文件明细。"""
    try:
        snap = job_repo.gc_reference_snapshot(None)
        candidates = {str(row["id"]) for row in snap["jobs"]
                      if row["id"] not in snap["protected_ids"]}
    except sqlite3.Error:
        candidates = set()
    total = reclaimable = 0
    seen: set[str] = set()
    days = fs.policy()
    for path, info in _job_files(Path(".")):
        total += info.st_size
        parts = path.parts
        if len(parts) >= 3 and parts[1] == "outputs" and parts[0] in candidates and _removable(path, info, days):
            reclaimable += info.st_size
            seen.add(parts[0])
    return {"total_bytes": total, "reclaimable_bytes": reclaimable, "candidate_count": len(seen)}


def _removable(path: Path, info: os.stat_result, days: dict[str, int]) -> bool:
    if info.st_nlink != 1 or path.suffix.lower() in fs.WEIGHT_SUFFIXES:
        return False
    kind = fs.category(path.name)
    return kind not in days or fs.expired(info.st_mtime, days[kind] * 24)


# 原始纳秒时间和设备号只在服务端比较。预览通过不透明摘要绑定所有目标，含未展开的文件。
_FileList = list[tuple[Path, list[int]]]


def _job_reclaimable_files(job_id: int) -> tuple[int, _FileList]:
    files = []
    total = 0
    days = fs.policy()
    for path, info in _job_files(Path(str(job_id)) / "outputs"):
        if _removable(path, info, days):
            total += info.st_size
            files.append((path, fs.stamp(info)))
    return total, sorted(files)


def _gc_scan(project_id: int | None = None) -> tuple[list[dict], int, dict[int, _FileList]]:
    snap = job_repo.gc_reference_snapshot(project_id)
    protected: set[int] = snap["protected_ids"]
    items: list[dict] = []
    file_map: dict[int, _FileList] = {}
    protected_count = 0

    for row in snap["jobs"]:
        jid = int(row["id"])
        if jid in protected:
            protected_count += 1
            continue
        size, files = _job_reclaimable_files(jid)
        if not files:
            continue
        status = str(row["status"])
        if status == "failed":
            reason = "失败历史作业残留产物"
        elif status == "cancelled":
            reason = "已取消作业残留产物"
        else:
            reason = "已被更新版本取代且未签字的冗余废片"
        base_out = Path(str(jid)) / "outputs"
        rel_files = [str(p.relative_to(base_out)) for p, _ in files]
        manifest = json.dumps([row["project_id"],jid,status,[(str(p), mark) for p, mark in files]])
        items.append({
            "job_id": jid,
            "project_id": int(row["project_id"]) if row["project_id"] is not None else None,
            "capability": str(row["capability"]),
            "status": status,
            "created_at": str(row["created_at"]),
            "bytes": size,
            "files": rel_files[:8],
            "file_count": len(files),
            "proof": hashlib.sha256(manifest.encode()).hexdigest(),
            "reason": reason,
        })
        file_map[jid] = files
    return items, protected_count, file_map


def gc_preview(project_id: int | None = None) -> dict:
    """只读预览可释放的历史废片清单与字节数；严格跳过最新成功、已签字及关联产物。"""
    items, protected_count, _ = _gc_scan(project_id)
    return {
        "project_id": project_id,
        "candidate_count": len(items),
        "reclaimable_bytes": sum(it["bytes"] for it in items),
        "protected_count": protected_count,
        "items": items,
    }


def _delete_gc_files(jid: int, files: _FileList) -> tuple[int, int]:
    job_freed = 0
    job_files = 0
    outputs_dir = jobfiles.job_dir(jid) / "outputs"
    days = fs.policy()
    for p, mark in files:
        try:
            with _open_job_directory(p.parent) as fd:
                info = os.stat(p.name, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or not _removable(p, info, days) or fs.stamp(info) != mark:
                    continue
                os.unlink(p.name, dir_fd=fd)
            sz = info.st_size
            job_freed += sz
            job_files += 1
        except OSError:
            continue
    if job_files:
        try:
            with _open_job_directory(outputs_dir.parent.relative_to(jobfiles.JOBS_DIR)) as fd:
                os.rmdir("outputs", dir_fd=fd)
        except OSError:
            pass
    return job_files, job_freed


def gc_execute(*, project_id: int | None = None, job_ids: list[int] | None = None,
               proofs: dict[str, str] | None = None) -> dict:
    """确认清理未受保护的历史废片文件（不动数据库审计行与受保护资产）。"""
    items, _, file_map = _gc_scan(project_id)
    item_by_id = {int(it["job_id"]): it for it in items}
    if job_ids is None:
        target_ids = [int(it["job_id"]) for it in items]
        skipped: list[int] = []
    else:
        wanted = []
        seen: set[int] = set()
        for raw in job_ids:
            jid = int(raw)
            if jid not in seen:
                seen.add(jid)
                wanted.append(jid)
        target_ids = [jid for jid in wanted if jid in item_by_id]
        skipped = [jid for jid in wanted if jid not in item_by_id]

    deleted_jobs = 0
    deleted_files = 0
    reclaimed_bytes = 0
    # 扫描在锁外。短批次复核与删除共用 SQLite 写锁，阻止跨进程签字/引用
    # 插队。这里不写数据库，也不假设回滚能还原文件；逐件统计实际删除量。
    batch_size = 32
    for start in range(0, len(target_ids), batch_size):
        batch = target_ids[start:start + batch_size]
        with transaction():
            current = job_repo.gc_reference_snapshot(project_id)
            eligible = {row["id"] for row in current["jobs"]} - current["protected_ids"]
            for jid in batch:
                if jid not in eligible or (proofs is not None and proofs.get(str(jid)) != item_by_id[jid]["proof"]):
                    skipped.append(jid)
                    continue
                count, freed = _delete_gc_files(jid, file_map[jid])
                if count != len(file_map[jid]):
                    skipped.append(jid)
                if count:
                    deleted_jobs += 1
                    deleted_files += count
                    reclaimed_bytes += freed
    return {
        "deleted_jobs": deleted_jobs,
        "deleted_files": deleted_files,
        "reclaimed_bytes": reclaimed_bytes,
        "skipped_job_ids": skipped,
    }
