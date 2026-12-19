"""审核、返工和合成共用的有序产物内容凭据。"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

import jobfiles
from file_state import file_sha256, unchanged


@dataclass(frozen=True)
class Fingerprint:
    version: str
    digests: tuple[str | None, ...]
    stamps: tuple[os.stat_result | None, ...]

    @property
    def encoded(self) -> str:
        return json.dumps(self.digests, separators=(",", ":"))

    def matches(self, manifest: list[dict]) -> bool:
        """写事务内只比路径指向的文件身份，不在写锁内重读大文件。"""
        if len(self.stamps) != len(manifest):
            return False
        for item, stamp in zip(manifest, self.stamps, strict=True):
            if stamp is None:
                if item["exists"]:
                    return False
                continue
            try:
                path = jobfiles.resolve_artifact(item["path"])
                if not path or not unchanged(stamp, path.stat()):
                    return False
            except OSError:
                return False
        return True


def fingerprint(manifest: list[dict], *, verify: bool = False) -> Fingerprint:
    """版本短码兼容 16 位接口，完整摘要单独保存在签字和合成快照里。"""
    digests: list[str | None] = []
    stamps: list[os.stat_result | None] = []
    for item in manifest:
        digest = None
        stamp = None
        try:
            path = jobfiles.resolve_artifact(item["path"]) if item["exists"] else None
            if path:
                before = path.stat()
                actual = file_sha256(path, verify=verify)
                if before.st_size == item["size"] and unchanged(before, path.stat()):
                    digest, stamp = actual, before
        except OSError:
            # 目录扫描后被替换、移除或无法读取。不能复用旧签字。
            pass
        digests.append(digest)
        stamps.append(stamp)
    return Fingerprint(version_for(manifest, digests), tuple(digests), tuple(stamps))


def version_for(manifest: list[dict], digests: list[str | None]) -> str:
    payload = [{**item, "sha256": digest} for item, digest in zip(manifest, digests, strict=True)]
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def original_matches(job, digest: str, index: int) -> bool:
    """有原件凭据时按件核对。没有回执的历史作业仍可重新审核当前文件。"""
    if job["provider_code"] == "mock" or job["capability"] not in ("video", "image", "audio"):
        return True
    imported = job["provider_code"] == "local-import"
    try:
        receipt = json.loads(job["params_json" if imported else "resources_json"] or "{}")
    except (TypeError, ValueError):
        return False
    if not isinstance(receipt, dict):
        return False
    if imported:
        return index == 0 and receipt.get("sha256") == digest
    expected = receipt.get("artifact_sha256")
    return expected is None or (isinstance(expected, list) and 0 <= index < len(expected)
                                and expected[index] == digest)
