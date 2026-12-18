"""原稿、候选入库和配音共享同一可见范围、命中依据和消歧顺序。"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from dialogue import dialogue_line
from repositories.content import assets
from repositories.extraction import runs

from .errors import ExtractConflict


def _key(word: str) -> str:
    return word.strip().lower()


class AssetIndex:
    def __init__(self, rows):
        self.words: dict[str, list[dict]] = defaultdict(list)
        self.buckets: dict[str, list[str]] = defaultdict(list)
        for row in rows:
            aliases = row["aliases"]
            if isinstance(aliases, str):
                try:
                    aliases = json.loads(aliases)
                except ValueError:
                    aliases = []
            name = row["name"].strip()
            words = [name, *(aliases if isinstance(aliases, list) else [])]
            for word in dict.fromkeys(_key(w) for w in words if isinstance(w, str) and w.strip()):
                if word not in self.words and len(word) >= 2:
                    self.buckets[word[:2]].append(word)
                self.words[word].append({
                    "id": row["id"], "name": name, "kind": row["kind"],
                    "scope": "global" if row["project_id"] is None else "project",
                    "via": "name" if word == _key(name) else "alias",
                })
        for group in self.buckets.values():
            group.sort(key=len, reverse=True)

    def choices(self, token: str, kind: str = "", bound=()) -> list[dict]:
        rows = [c for c in self.words.get(_key(token), []) if not kind or c["kind"] == kind]
        pinned = [c for c in rows if c["id"] in bound]
        if pinned:
            return sorted(pinned, key=lambda c: c["id"])

        def rank(c):
            return c["via"] != "name", c["scope"] != "project"

        best: dict[str, tuple] = {}
        for c in rows:
            best[c["kind"]] = min(rank(c), best.get(c["kind"], rank(c)))
        return sorted((c for c in rows if rank(c) == best[c["kind"]]), key=lambda c: c["id"])

    def scan(self, text: str):
        value = text.lower()
        pos = 0
        while pos < len(value) - 1:
            for word in self.buckets.get(value[pos:pos + 2], ()):
                if value.startswith(word, pos):
                    yield word
                    pos += len(word)
                    break
            else:
                pos += 1

    def shot(self, payload: dict, bound=()) -> list[dict]:
        # 场景和说话人的类型是确定的。相同字样在摘要中出现时不再二次盲猜。
        slots: dict[str, set[str]] = defaultdict(set)
        scene = _key(payload.get("scene") or "")
        if scene:
            slots[scene].add("scene")
        dialogue = payload.get("dialogue") or []
        for line in dialogue:
            part = dialogue_line(line, self.words, [], explicit=True)
            if part and part[0]:
                slots[_key(part[0])].add("character")
        for ref in payload.get("asset_refs") or []:
            slots[_key(ref)]
        for text in [payload.get("summary") or "", *dialogue]:
            for word in self.scan(text):
                slots[word]
        result = []
        for word, kinds in slots.items():
            for kind in sorted(kinds or {""}):
                options = self.choices(word, kind, bound)
                if options:
                    result.append({"token": word, "kind": kind, "candidates": options})
        return result


def asset_import_plan(run_id, project_id, form):
    """待一起创建的候选暂用负号，预览无写入。导入事务内按同一份规则复算。"""
    entries = runs.items(run_id)
    pending = set(form.asset_item_ids)
    visible = [dict(r) for r in assets.list_visible(project_id)]
    local = {(a["kind"], _key(a["name"])) for a in visible if a["project_id"] is not None}
    bound = set()
    for row in entries:
        if row["kind"] == "shot":
            continue
        if row["asset_id"] and row["status"] in ("accepted", "merged"):
            bound.add(row["asset_id"])
        if row["id"] in pending and row["status"] == "pending":
            p = json.loads(row["payload"])
            # 已存在的同名项目资产无法再次创建。交给已有入库冲突提示，不提供无效的选择。
            if (row["kind"], _key(p["name"])) not in local:
                visible.append({"id": -row["id"], "kind": row["kind"], "project_id": project_id,
                                "name": p["name"], "aliases": p.get("aliases", [])})
            pending.remove(row["id"])
    if pending:
        raise ExtractConflict("所选资产不属于本批待处理候选，请刷新后重选")
    index = AssetIndex(visible)
    selected = set(form.item_ids) if form.item_ids is not None else None
    matches: list[dict] = []
    for row in entries:
        if row["kind"] != "shot" or row["status"] not in ("pending", "accepted"):
            continue
        if selected is not None and row["id"] not in selected:
            continue
        p = json.loads(row["payload"])
        matches.extend({"item_id": row["id"], "seq": p.get("index"), **hit}
                       for hit in index.shot(p, bound))
    digest = hashlib.sha256(json.dumps(matches, sort_keys=True).encode()).hexdigest()
    return {"matches": matches, "digest": digest}


def resolve_asset_plan(plan, form) -> tuple[dict[int, list[int]], dict[tuple[int, str], int]]:
    if form.match_digest and form.match_digest != plan["digest"]:
        raise ExtractConflict("资产匹配已变化，请重新核对后导入")
    choices = {(b.item_id, b.token, b.kind): b.asset_id for b in form.bindings}
    if len(choices) != len(form.bindings):
        raise ExtractConflict("同一处资产引用只能选择一次")
    result: dict[int, list[int]] = defaultdict(list)
    speakers: dict[tuple[int, str], int] = {}
    for hit in plan["matches"]:
        ids = [c["id"] for c in hit["candidates"]]
        chosen = choices.pop((hit["item_id"], hit["token"], hit["kind"]), None)
        if chosen is None and len(ids) == 1:
            chosen = ids[0]
        if chosen not in ids:
            raise ExtractConflict(f"「{hit['token']}」匹配到多个资产或原选择已失效，请先确认")
        if hit["kind"] == "character":
            speakers[hit["item_id"], hit["token"]] = chosen
        if chosen not in result[hit["item_id"]]:
            result[hit["item_id"]].append(chosen)
            if len(result[hit["item_id"]]) > 40:
                raise ExtractConflict("单镜最多引用 40 个资产，请拆分该镜头后导入")
    if choices:
        raise ExtractConflict("资产选择不属于当前镜头，请重新核对")
    return result, speakers
