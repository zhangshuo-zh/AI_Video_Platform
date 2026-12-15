"""正文范围、资产及参考文档上下文。"""
import docai
from collections.abc import Iterable
from dataclasses import dataclass
from models import ASSET_KINDS
from repositories.content import assets, shots
from repositories.documents import documents
from repositories.knowledge import knowledge
from workspace import PathError
from ..documents import read_content
from ..errors import Conflict, DocAiJobMissing
from ..jobs import shot_asset_ids
from ..knowledge import _json_list


def _ai_input(doc, operation: str, scope: str, start: int,
              end: int, selection_text: str) -> tuple[dict, dict]:
    """读盘上正文并收敛范围。所有 AI 入口都先过这一条，口径只有一份。"""
    data = read_content(doc)
    part = docai.resolve_scope(data["content"], operation, scope, start, end,
                               selection_text)
    return data, part


CONTEXT_ASSETS_MAX_CHARS = 4000


CONTEXT_REF_DOC_MAX_CHARS = 6000


CONTEXT_TOTAL_MAX_CHARS = 15000


CONTEXT_MAX_REF_DOCS = 2


def _bounded_lines(header: str, lines: Iterable[str], limit: int) -> tuple[str, int]:
    text = header
    count = 0
    for line in lines:
        room = limit - len(text) - 1
        if room <= 2:  # 至少容纳列表标记与内容
            break
        text += "\n" + line[:room]
        count += 1
    return (text if count else ""), count


def _asset_line(asset) -> str:
    aliases = "、".join(str(a) for a in _json_list(asset["aliases"]) if a)
    name = asset["name"] + (f"（别名：{aliases}）" if aliases else "")
    detail = " / ".join(x for x in (asset["summary"], asset["consistency_prompt"]) if x)
    return f"- [{ASSET_KINDS[asset['kind']]}] {name}" + (f"：{detail}" if detail else "")


def _affix_line(affix) -> str:
    terms = [f"正向：{affix['positive']}"] if affix["positive"] else []
    if affix["negative"]:
        terms.append(f"负向：{affix['negative']}")
    return f"- {affix['name']}" + ("：" + " / ".join(terms) if terms else "")


def _ordered_visible_assets(doc) -> tuple[list, set[int]]:
    """当前文档视角的有序可见资产 ＋ 本集已关联资产 ID 集合。

    排序口径：本集分镜已关联的优先，其次本项目自有，最后全局池；
    稳定排序保住同档内仓储层的 kind/name 顺序。可见清单与分镜关联
    这两次查询收在这一处，上下文拼装与 options 清单共用同一口径。
    """
    project_id = doc["project_id"]
    visible = assets.list_visible(project_id)
    linked: set[int] = set()
    if doc["episode_id"] is not None:
        linked = {aid for shot in shots.list_by_episode(doc["episode_id"])
                  for aid in shot_asset_ids(shot)}
        visible.sort(key=lambda a: (a["id"] not in linked, a["project_id"] != project_id))
    return visible, linked


@dataclass
class _OptionAssets:
    visible: list
    linked: set[int]
    affixes: list

    @classmethod
    def load(cls, doc):
        return cls(*_ordered_visible_assets(doc), knowledge.list_affixes(doc["project_id"]))

    def cards(self) -> list[dict]:
        return [{
            "id": a["id"], "kind": a["kind"],
            "kind_label": ASSET_KINDS.get(a["kind"], a["kind"]),
            "name": a["name"], "is_linked": a["id"] in self.linked,
        } for a in self.visible]


def build_doc_ai_context(doc, *, include_assets: bool = False,
                         asset_ids: list[int] | None = None,
                         ref_doc_ids: list[int] | None = None, operation: str = "",
                         options: _OptionAssets | None = None) -> dict:
    ids = list(dict.fromkeys(ref_doc_ids or []))
    if len(ids) > CONTEXT_MAX_REF_DOCS:
        raise docai.DocAiInvalid("最多只能选择 2 篇参考文档")
    if doc["id"] in ids:
        raise docai.DocAiInvalid("不能将当前文档自身作为参考文档")
    project_id = doc["project_id"]
    refs = []
    for rid in ids:
        ref = documents.get(rid) if 0 < rid < 2**63 else None
        if ref is None or ref["project_id"] != project_id:
            raise DocAiJobMissing("参考文档不存在")
        refs.append(ref)

    text = ""
    asset_count = affix_count = 0
    picked_asset_ids: list[int] = []
    # asset_ids=None 是老语义：include_assets 决定带不带全部可见资产；
    # 给了列表（含空列表）就是精细点选：只带选中项，逐项校验可见性。
    if include_assets or asset_ids is not None:
        visible = options.visible if options else _ordered_visible_assets(doc)[0]
        if asset_ids is None:
            chosen = visible
        else:
            picked = list(dict.fromkeys(asset_ids))
            if len(picked) > 50:
                raise docai.DocAiInvalid("最多只能选择 50 项资产")
            visible_map = {a["id"]: a for a in visible}
            if any(aid not in visible_map for aid in picked):
                raise DocAiJobMissing("参考资产不存在")
            chosen = [visible_map[aid] for aid in picked]

        affixes = ""
        if operation == "prompt" and include_assets:
            rows = options.affixes if options else knowledge.list_affixes(project_id)
            lines = (_affix_line(a) for a in rows if a["is_default"])
            # 两类设定共享预算，有资产时为其保留至少一半空间。
            # 精细点选按选中项判断：空选时画风独享全额预算。
            limit = CONTEXT_ASSETS_MAX_CHARS // 2 if chosen else CONTEXT_ASSETS_MAX_CHARS
            affixes, affix_count = _bounded_lines("【项目默认画风词缀】", lines, limit)
        asset_limit = CONTEXT_ASSETS_MAX_CHARS - (len(affixes) + 2 if affixes else 0)
        asset_text, asset_count = _bounded_lines("【资产设定】", map(_asset_line, chosen), asset_limit)
        text = "\n\n".join(filter(None, (asset_text, affixes)))
        # 只记真正进了提示词的 ID：被预算截断在外的不算“已带入”。
        picked_asset_ids = [a["id"] for a in chosen[:asset_count]]

    included = []
    for ref in refs:
        try:
            body = read_content(ref)["content"].strip()
        except (OSError, PathError, UnicodeError) as err:
            raise Conflict(f"无法读取参考文档《{ref['title']}》，请检查工作区文件或取消引用") from err
        if not body:
            continue
        header = ("\n\n" if text else "") + f"【参考文档：{ref['title']}】\n"
        room = CONTEXT_TOTAL_MAX_CHARS - len(text) - len(header)
        earlier = (ref["episode_id"] is not None and doc["episode_id"] is not None
                   and (ref["episode_seq"] or 0) < (doc["episode_seq"] or 0))
        if len(body) > min(room, CONTEXT_REF_DOC_MAX_CHARS):
            marker = "……（前文省略）\n" if earlier else "\n……（后文省略）"
            take = min(CONTEXT_REF_DOC_MAX_CHARS, room - len(marker))
            if take <= 0:
                continue
            body = marker + body[-take:] if earlier else body[:take] + marker
        text += header + body
        included.append(ref["id"])

    counts = [f"{n} {unit}" for n, unit in (
        (asset_count, "项资产设定"), (affix_count, "项默认画风词缀"),
        (len(included), "篇参考文档")) if n]
    summary = "已带入 " + "、".join(counts) + f"（约 {len(text)} 字）" if text else ""
    return {"text": text, "chars": len(text), "summary": summary, "asset_count": asset_count,
            "affix_count": affix_count, "ref_doc_ids": included, "asset_ids": picked_asset_ids}
