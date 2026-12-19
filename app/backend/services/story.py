"""Author facts, related evidence and version checks. No inferred relationships."""
import json
import sqlite3
from typing import Any

from db import transaction
from repositories import story
from schemas.story import StoryEntry
from services.jobs_pkg.source import shot_asset_ids, shot_variant_ids


class StoryError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _entry(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["asset_ids"] = json.loads(item.pop("asset_ids_json"))
    item["basis"] = json.loads(item.pop("basis_json"))
    return item


class StoryIndex:
    def __init__(self, pid: int):
        self.rows = story.catalog(pid)
        self.lookup = {key: {r["id"]: r for r in rows} for key, rows in self.rows.items()}

    def check(self, item: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        warnings = []
        basis = {}
        eid = item["episode_id"]
        if eid and eid not in self.lookup["episodes"]:
            warnings.append("分集已移除")
        for key, table, name, version in (("rule", "entries", "世界观", "revision"),
                                          ("shot", "shots", "分镜", "revision"),
                                          ("document", "documents", "文档", "git_commit")):
            ref = item[key + "_id"]
            if not ref:
                continue
            source = self.lookup[table].get(ref)
            if source is None or (key == "rule" and source["kind"] != "world"):
                warnings.append(f"{name}不存在或不可关联")
                continue
            if key != "rule" and source["episode_id"] and eid != source["episode_id"]:
                warnings.append(f"{name}与分集不一致")
            basis[key] = source[version]
        for i, aid in enumerate(item["asset_ids"]):
            asset = self.lookup["assets"].get(aid)
            if asset is None:
                warnings.append(f"资产 #{aid} 不可用")
            elif item["kind"] == "relation" and i < 2 and asset["kind"] != "character":
                warnings.append("关系双方需要是角色")
        return warnings, basis

    def view(self, row: sqlite3.Row) -> dict[str, Any]:
        item = _entry(row)
        warnings, basis = self.check(item)
        for k, label in (("rule", "世界观"), ("document", "文档提交"), ("shot", "分镜")):
            if k in basis and basis[k] != item["basis"].get(k):
                warnings.append(f"{label}已更新")
        return {**item, "warnings": warnings}

    def data(self) -> dict[str, Any]:
        return {
            "entries": [self.view(r) for r in self.rows["entries"]],
            "episodes": [dict(r) for r in self.rows["episodes"]],
            "documents": [dict(r) for r in self.rows["documents"]],
            "shots": [{**dict(r), "asset_ids": sorted(shot_asset_ids(r) & self.lookup["assets"].keys()),
                       "variant_ids": sorted(shot_variant_ids(r))} for r in self.rows["shots"]],
        }

    def current(self, entry_id: int, revision: int | None) -> sqlite3.Row:
        existing = self.lookup["entries"].get(entry_id)
        if existing is None:
            raise StoryError("设定条目不存在", 404)
        if existing["revision"] != revision:
            raise StoryError("条目已被其他人修改，请刷新后核对")
        return existing


def save_story(pid: int, payload: StoryEntry, entry_id: int | None = None) -> dict[str, Any]:
    with transaction():
        index = StoryIndex(pid)
        values = payload.model_dump()
        if entry_id is not None:
            current = index.current(entry_id, values.get("expected_revision"))
            if current["kind"] != payload.kind:
                raise StoryError("不能更改条目类别", 422)
        warnings, basis = index.check(values)
        if warnings:
            raise StoryError("、".join(warnings), 422)
        if basis != payload.basis:
            raise StoryError("关联来源版本已变化或未提供，请刷新后核对")
        return index.view(story.save(pid, values, entry_id))


def remove_story(pid: int, entry_id: int, revision: int) -> None:
    with transaction():
        index = StoryIndex(pid)
        index.current(entry_id, revision)
        if any(r["rule_id"] == entry_id for r in index.rows["entries"]):
            raise StoryError("还有角色关系或剧情事件引用这条世界观，请先解除关联")
        story.remove(pid, entry_id, revision)


def story_notebook(pid: int):
    index = StoryIndex(pid)
    for kind, label in (("world", "世界观"), ("relation", "角色关系"), ("event", "剧情时间线")):
        rows = [r for r in index.rows["entries"] if r["kind"] == kind]
        if rows:
            yield f"## {label}"
        for row in rows:
            item = index.view(row)
            names = [index.lookup["assets"][aid]["name"] if aid in index.lookup["assets"]
                     else f"失效资产 #{aid}" for aid in item["asset_ids"]]
            if kind == "relation":
                names[:2] = [" → ".join(names[:2])]
            when = f"{row['story_order']} · {row['time_label']} " if kind == "event" else ""
            yield f"- {when}{row['title']} {' / '.join(names)}"
            if row["body"]:
                yield row["body"]
            if row["concern"] or item["warnings"]:
                yield "  待核对 · " + "、".join(filter(None, [row["concern"], *item["warnings"]]))
            yield ""
