"""作业服务 source 域。"""
from repositories.content import assets, shots, variants
from repositories.jobs import jobs as job_repo
import hashlib
import json
import sqlite3

from log import get_logger
from schemas.content import ShotJobSummary
from .shot_summary import shot_job_summaries, shot_media_states





def shot_source_version(shot, loaded_assets: dict | None = None,
                        loaded_variants: dict | None = None) -> str:
    """兼容旧作业、去重和局部返工的源指纹。0093 后的作业按实际输入另判变化。

    为什么不覆盖模型与参数：换模型不改变"这一镜讲什么、引用谁"，那是 Job 参数
    快照与成本账要回答的问题；把模型塞进指纹会让"换条便宜的轨"变成"素材过期"，
    反而逼人重跑一遍已经能用的片子。

    资产那边用 `updated_at`＋一致性提示词＋参考图清单：参考图被换掉、定妆描述被改，
    都会让这一镜的画面依据变掉，旧视频就不该还挂着"已签"。

    0034 起再叠一层**形态**（这一镜用的是哪套衣服）：形态的描述与图同样是画面依据，
    改了形态而不让旧产物过期，等于承认"改衣服不用重跑"——那正是任务书 §6.3
    要防的"仅修改服装却意外改变人物身份"里的前半段。

    `loaded_assets`／`loaded_variants` 是给"一集几十镜一起算"的调用方留的口子
    （分镜列表、生产前检查）：它们本来就要把这一集的资产读一遍，逐镜再 `get()`
    会把一次列表打成几十次回库。传了就只查这一份字典，没传就自己回库。
    """
    try:
        ids = [int(x) for x in json.loads(shot["asset_ids"] or "[]")]
    except (TypeError, ValueError):
        ids = []
    try:
        # 老库读出来的行可能还没有这一列（0034 未跑到的测试夹具）：按空清单处理，
        # 不抛——指纹要能算，"没有形态引用"本来就是空清单的意思。
        vids = ([int(x) for x in json.loads(shot["variant_ids"] or "[]")]
                if "variant_ids" in shot.keys() else [])
    except (TypeError, ValueError):
        vids = []
    parts = {
        "summary": shot["summary"],
        "prompt": shot["prompt"],
        "duration": round(float(shot["duration"] or 0), 3),
        "assets": [],
        "variants": [],
    }
    if ids and loaded_assets is None:
        loaded_assets = assets.get_many(ids)
    for asset_id in ids:
        row = (loaded_assets or {}).get(asset_id)
        parts["assets"].append({
            "id": asset_id,
            "updated_at": row["updated_at"] if row else "",
            "consistency_prompt": row["consistency_prompt"] if row else "",
            "ref_images": row["ref_images"] if row else "",
        })
    if vids and loaded_variants is None:
        loaded_variants = variants.get_many(vids)
    for variant_id in vids:
        row = (loaded_variants or {}).get(variant_id)
        parts["variants"].append({
            "id": variant_id,
            "updated_at": row["updated_at"] if row else "",
            "prompt": row["prompt"] if row else "",
            "ref_images": row["ref_images"] if row else "",
        })
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]





def load_shot_references(rows: list, project_id: int | None) -> tuple[dict, dict]:
    """分镜列表和合成共用两次批量读取。旧镜头可能只存了形态，须从形态回查资产。"""
    asset_ids: set[int] = set()
    variant_ids: set[int] = set()
    for shot in rows:
        asset_ids.update(shot_asset_ids(shot))
        variant_ids.update(shot_variant_ids(shot))
    return _scoped_references(asset_ids, variant_ids, project_id)


def _scoped_references(asset_ids: set[int], variant_ids: set[int], project_id: int | None, *,
                       purposes: bool = False) -> tuple[dict, dict]:
    """分镜和成片按归属过滤同一批主资产与形态。"""
    forms = variants.get_many(variant_ids) if variant_ids else {}
    ids = asset_ids.union(v["asset_id"] for v in forms.values())
    owners = (assets.get_many(ids, with_image_purposes=True) if purposes else assets.get_many(ids)) if ids else {}
    if project_id is not None:
        owners = {aid: a for aid, a in owners.items() if a["project_id"] in (None, project_id)}
        forms = {vid: v for vid, v in forms.items() if v["asset_id"] in owners}
    return owners, forms


def continuity_assets(shot, owners: dict, forms: dict) -> list[dict]:
    """仅记录本镜引用的名称、类型和稳定编号，同名资产与形态按父资产主键区分。"""
    by_owner: dict[int, list[dict]] = {}
    for vid in sorted(shot_variant_ids(shot)):
        variant = forms.get(vid)
        if variant is not None:
            by_owner.setdefault(variant["asset_id"], []).append({"id": vid, "name": variant["name"]})
    return [
        {"id": aid, "kind": owners[aid]["kind"], "name": owners[aid]["name"],
         "variants": by_owner.get(aid, [])}
        for aid in sorted(shot_asset_ids(shot) | by_owner.keys()) if aid in owners
    ]


def shots_view(episode_id: int, *, job_project_id: int | None = None,
               asset_project_id: int | None = None) -> list[dict]:
    """按集批量读取，作业摘要和「源已变」共用每镜工作版视频。"""
    rows = shots.list_by_episode(episode_id)
    summaries: dict[int, ShotJobSummary] | None = None
    if job_project_id is not None and rows:
        try:
            aggregates = job_repo.shot_job_aggregates(episode_id, job_project_id)
            states = shot_media_states(aggregates)
            summaries = shot_job_summaries(aggregates, states)
        except (sqlite3.Error, OSError) as exc:
            get_logger(__name__).warning("shot_summary_unavailable episode=%d error=%s",
                                         episode_id, type(exc).__name__)
    if summaries is not None:
        latest = {row["shot_id"]: row for row in aggregates
                  if row["capability"] == "video" and row["media_id"] is not None}
    else:
        from services.artifact_state import load_artifact_states
        latest = job_repo.working_videos(episode_id)
        states = load_artifact_states(job for job in latest.values() if job["source_action_json"])
    scope = rows if asset_project_id is not None else [row for row in rows if row["id"] in latest]
    loaded, loaded_variants = load_shot_references(scope, asset_project_id)
    out = []
    for row in rows:
        job = latest.get(int(row["id"]))
        stale = bool(job and job_source_stale(
            job, shot=row, loaded_assets=loaded, loaded_variants=loaded_variants,
            state=states.get(job["media_id"] if summaries is not None else job["id"])))
        summary = (summaries.get(int(row["id"])) or ShotJobSummary()) if summaries is not None else None
        refs = continuity_assets(row, loaded, loaded_variants) if asset_project_id is not None else None
        out.append({"shot": row, "source_stale": stale, "job_summary": summary, "continuity_assets": refs})
    return out





def shot_asset_ids(shot) -> set[int]:
    """镜头行里的 `asset_ids`（JSON 文本）→ 整数集合。坏数据当空清单。"""
    try:
        return {int(x) for x in json.loads(shot["asset_ids"] or "[]")}
    except (TypeError, ValueError):
        return set()





def shot_variant_ids(shot) -> set[int]:
    """同上，读 `variant_ids`（0034）。列还不存在时当空清单，不抛。"""
    try:
        if "variant_ids" not in shot.keys():
            return set()
        return {int(x) for x in json.loads(shot["variant_ids"] or "[]")}
    except (TypeError, ValueError):
        return set()





def job_source_stale(job, shot=None, loaded_assets: dict | None = None,
                     loaded_variants: dict | None = None, *, state=None) -> bool:
    """这条作业的产物是不是基于**旧版**分镜／资产生的。

    没有 `source_version` 的作业（0031 之前落的）一律不判过期：那时候平台确实
    没记过源内容，硬判成过期会把历史作业全打成废纸，也会让已经签过字的片子凭空失效。

    **0034 加形态列之后，旧作业的指纹仍然对不上**——那不是 bug，是事实：
    那些产物确实是在"镜头没有形态引用"的世界里生的，而这一镜现在指到了某个形态上，
    画面依据变了。要保住旧产物就得保住它当时的形态引用，而当时没记（记在
    `source_version` 那个哈希里，反推不出来）。所以这里照实标过期，
    由人决定重跑还是接受，而不是替平台编一个"应该还是可用的"。

    `shot`／`loaded_assets`／`loaded_variants` 是同一次列表里已经在手的行；
    不传就自己回库（单条检查那条路）。
    """
    keys = job.keys()
    version = job["source_version"] if "source_version" in keys else ""
    if not version:
        return False
    shot_id = job["shot_id"] if "shot_id" in keys else None
    if not shot_id:
        return False
    if shot is None:
        shot = shots.get(int(shot_id))
    if shot is None:
        return False
    if ("source_inputs_json" in keys and job["source_inputs_json"]) or (
            "source_action_json" in keys and job["source_action_json"]):
        from .dependencies import inspect_source, source_action
        report = inspect_source(job, shot, loaded_assets, loaded_variants)
        if not report["changes"]:
            return False
        action = source_action(job, report, state)
        return not action or action["action"] != "reuse"
    return shot_source_version(shot, loaded_assets, loaded_variants) != version
