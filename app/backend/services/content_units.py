"""创作单元、分镜与资产元数据业务；权限由路由先行检查。"""

import json
import unicodedata

from pydantic import ValidationError

import asset_studio
from db import transaction
from schemas.content import AssetImageSource, EpisodeReorderIn, clean_appearance_attrs
from repositories import asset_images
from models import (ASSET_KINDS, asset_version, EpisodeAssetPresetIn, AssetCoverIn, AssetIn, AssetFormSummary, AssetOut, AssetProfileIn, AssetProfileOut,
                    AssetShotOut, EpisodeIn, EpisodeOut, EpisodeStatusIn, profile_version,
                    ShotIn, ShotOut, ShotPatchIn, ShotUpdateIn, ShotReferenceRequirement, ShotReorderIn,
                    VariantOut)
from repositories.content import _images_of, assets, episodes, shots
from repositories.content import profiles as profile_repo
from repositories.content import variants as variant_repo

from .content_operations import (ContentOperationError, _clean_aliases, _checked_asset_ids, _checked_variant_ids,
                                 _variant_labels, _shot_form_fields, _check_shot_revision)
from .cascade import clean_tags, delete_episode_cascade
from .jobs import shot_variant_ids, shots_view

_ASSET_SCOPES = ("project", "global", "all")


def list_episodes(project_id: int) -> list[EpisodeOut]:
    return [EpisodeOut.from_row(row) for row in episodes.list_by_project(project_id)]


def create_episode(project_id: int, payload: EpisodeIn) -> EpisodeOut:
    title = payload.title.strip()
    if not title:
        raise ContentOperationError(status_code=422, detail="标题不能为空")
    return EpisodeOut.from_row(episodes.create(project_id, title))


def set_episode_status(episode_id: int, payload: EpisodeStatusIn) -> EpisodeOut:
    """分集状态：draft|active|done。项目中心的"已定稿 N/M 集"就是它的聚合。

    权限走 doc:write——改集状态的东家是创作中心，项目中心只显示不改。
    """
    row = episodes.set_status(episode_id, payload.status)
    if row is None:
        raise ContentOperationError(status_code=404, detail="创作单元不存在")
    return EpisodeOut.from_row(row)


def rename_episode(episode_id: int, payload: EpisodeIn) -> EpisodeOut:
    """重命名创作单元（集）。"""
    title = payload.title.strip()
    if not title:
        raise ContentOperationError(status_code=422, detail="标题不能为空")
    row = episodes.rename(episode_id, title)
    if row is None:
        raise ContentOperationError(status_code=404, detail="创作单元不存在")
    return EpisodeOut.from_row(row)


def delete_episode(episode_id: int, actor: str) -> None:
    # 走 services 的那一条而不是直接 episodes.delete()：文档行是 SQL 级联带走的，
    # 正文文件不在数据库里，行一删路径就查不回来了（详见 delete_episode_cascade）。
    if not delete_episode_cascade(episode_id, actor=actor):
        raise ContentOperationError(status_code=404, detail="创作单元不存在")


def reorder_episodes(project_id: int, payload: EpisodeReorderIn) -> list[EpisodeOut]:
    """按给定列表重排项目下全部分集的 seq。"""
    current = episodes.list_by_project(project_id)
    expected = {int(row["id"]) for row in current}
    ordered = list(payload.episode_ids)
    if len(ordered) != len(set(ordered)) or set(ordered) != expected:
        raise ContentOperationError(status_code=422, detail="分集序号列表需完整覆盖当前项目分集且不能重复")
    rows = episodes.reorder(project_id, ordered)
    return [EpisodeOut.from_row(row) for row in rows]


def list_shots(episode_id: int, *, job_project_id: int | None = None,
               asset_project_id: int | None = None) -> list[ShotOut]:
    items = shots_view(episode_id, job_project_id=job_project_id, asset_project_id=asset_project_id)
    result = []
    for item in items:
        row, refs = item["shot"], item["continuity_assets"]
        # 标签直接取同一份可见引用，不回库拼接、也不暴露越界资产名。
        labels = {v["id"]: f"{a['name']} · {v['name']}" for a in refs or [] for v in a["variants"]}
        if refs is not None:
            for vid in shot_variant_ids(row):
                labels.setdefault(vid, f"#{vid}（形态已删）")
        result.append(ShotOut.from_row(row, source_stale=item["source_stale"], job_summary=item["job_summary"],
                                       variant_labels=labels,
                                       continuity_assets=refs if job_project_id is not None else None))
    return result


def _episode_presets(episode_id: int) -> dict:
    row = episodes.get(episode_id)
    if row is None:
        raise ContentOperationError(404, "创作单元不存在")
    return json.loads(row["asset_presets"])


def episode_asset_presets(episode_id: int, project_id: int) -> list[dict]:
    presets = _episode_presets(episode_id)
    asset_ids = {asset_id for preset in presets.values() for asset_id in preset["asset_ids"]}
    variant_ids = {variant_id for preset in presets.values() for variant_id in preset["variant_ids"]}
    available_assets = assets.usable_ids(project_id, list(asset_ids))
    available_variants = variant_repo.usable_ids(project_id, list(variant_ids))
    return [{
        "name": name,
        **({"scene_refs": True} if "scene_refs" in preset else {}),
        "asset_ids": [i for i in preset["asset_ids"] if i in available_assets],
        "variant_ids": [i for i in preset["variant_ids"] if i in available_variants],
        "missing": (sum(i not in available_assets for i in preset["asset_ids"])
                    + sum(i not in available_variants for i in preset["variant_ids"])),
    } for name, preset in presets.items()]


def check_preset_slot(presets: dict, name: str) -> None:
    if not name:
        raise ContentOperationError(422, "请填写搭配名称")
    if name in presets:
        raise ContentOperationError(409, "此集已有同名搭配，请另取名称或先删除旧搭配")
    if len(presets) >= 50:
        raise ContentOperationError(422, "每集最多保存 50 套资产搭配")


def save_episode_asset_preset(episode_id: int, project_id: int, payload: EpisodeAssetPresetIn) -> None:
    name = payload.name.strip()
    with transaction():
        presets = _episode_presets(episode_id)
        check_preset_slot(presets, name)
        asset_ids = _checked_asset_ids(project_id, payload.asset_ids)
        variant_ids = _checked_variant_ids(project_id, payload.variant_ids, asset_ids)
        if not asset_ids:
            raise ContentOperationError(422, "请先选择要保存的资产")
        presets[name] = {"asset_ids": asset_ids, "variant_ids": variant_ids}
        episodes.set_asset_presets(episode_id, presets)


def delete_episode_asset_preset(episode_id: int, name: str) -> None:
    with transaction():
        presets = _episode_presets(episode_id)
        if name in presets:
            del presets[name]
            episodes.set_asset_presets(episode_id, presets)


def _purpose_key(purpose: str) -> str:
    return unicodedata.normalize("NFKC", purpose).strip().casefold()


def _missing_reference_purposes(shot_rows: list[ShotOut], asset_rows: dict,
                                variant_rows: dict, project_id: int) -> list[dict]:
    missing = []
    known_purposes: dict[tuple[int, int | None], set[str]] = {}
    for shot in shot_rows:
        for item in shot.reference_requirements:
            if item.asset_id not in shot.asset_ids:
                continue
            parent = asset_rows.get(item.asset_id)
            if parent is None or parent["project_id"] not in (None, project_id):
                continue
            key = (item.asset_id, item.variant_id)
            if key not in known_purposes:
                row = parent
                if item.variant_id is not None:
                    row = variant_rows.get(item.variant_id)
                    if row is None or row["asset_id"] != item.asset_id:
                        continue
                labels = json.loads(row["image_purposes"])
                known_purposes[key] = {_purpose_key(labels[path])
                                       for path in _images_of(row) if path in labels}
            if item.variant_id is not None and item.variant_id not in shot.variant_ids:
                continue
            purpose_key = _purpose_key(item.purpose)
            if purpose_key not in known_purposes[key]:
                missing.append({"seq": shot.seq, "purpose_key": purpose_key, **item.model_dump()})
    return missing


def _checked_reference_requirements(requirements: list[ShotReferenceRequirement],
                                    asset_ids: list[int], variant_ids: list[int],
                                    *, allow_removed: bool = False) -> list[dict]:
    if not requirements:
        return []
    owners = {vid: row["asset_id"] for vid, row in variant_repo.get_many(variant_ids).items()}
    seen: set[tuple[int, int | None, str]] = set()
    checked = []
    for item in requirements:
        valid = item.asset_id in asset_ids and (
            item.variant_id is None or owners.get(item.variant_id) == item.asset_id)
        if not valid and allow_removed:
            continue
        if not valid:
            raise ContentOperationError(422, "参考图用途必须属于本镜已引用的资产或形态")
        purpose = item.purpose.strip()
        purpose_key = _purpose_key(purpose)
        if not purpose_key:
            raise ContentOperationError(422, "参考图用途不能为空")
        key = (item.asset_id, item.variant_id, purpose_key)
        if key not in seen:
            seen.add(key)
            checked.append({"asset_id": item.asset_id, "variant_id": item.variant_id, "purpose": purpose})
    return checked


def asset_preparation(episode_id: int, project_id: int, *, for_progress: bool = False) -> dict:
    return prepare_assets_by_episode([episode_id], project_id, for_progress=for_progress)[episode_id]


def prepare_assets_by_episode(ids: list[int], project_id: int, *, for_progress: bool) -> dict[int, dict]:
    """共享资产与形态只读一遍。用途按集分开比对，不混用两集的同序号分镜。"""
    grouped: dict[int, list[ShotOut]] = {eid: [] for eid in ids}
    for row in shots.list_by_episodes(ids):
        shot = ShotOut.from_row(row)
        grouped[shot.episode_id].append(shot)
    asset_ids = {eid: {aid for shot in group for aid in shot.asset_ids} for eid, group in grouped.items()}
    variant_ids = {eid: {vid for shot in group for vid in shot.variant_ids} for eid, group in grouped.items()}
    asset_rows = assets.get_many({a for group in asset_ids.values() for a in group}, with_image_purposes=True)
    variant_rows = variant_repo.get_many({v for group in variant_ids.values() for v in group})
    return {
        eid: _prepare_assets(grouped[eid], project_id,
                             {k: asset_rows[k] for k in sorted(asset_ids[eid]) if k in asset_rows},
                             {k: variant_rows[k] for k in sorted(variant_ids[eid]) if k in variant_rows},
                             for_progress=for_progress) for eid in ids
    }


def _prepare_assets(shot_rows: list[ShotOut], project_id: int, asset_rows: dict, variant_rows: dict,
                    *, for_progress: bool) -> dict:
    return {
        "shots": [{"id": shot.id, "seq": shot.seq, "asset_ids": shot.asset_ids, "variant_ids": shot.variant_ids,
                   **({"has_prompt": bool(shot.prompt.strip())} if for_progress else {})}
                  for shot in shot_rows],
        "missing_purposes": _missing_reference_purposes(shot_rows, asset_rows, variant_rows, project_id),
        "assets": [{
            "id": row["id"], "kind": row["kind"], "name": row["name"],
            "is_global": row["project_id"] is None, "image_count": len(_images_of(row)),
            **({"has_consistency": bool((row["consistency_prompt"] or "").strip())} if for_progress else {}),
        } for row in asset_rows.values() if row["project_id"] in (None, project_id)],
        "variants": [{
            "id": row["id"], "asset_id": row["asset_id"], "name": row["name"],
            "image_count": len(_images_of(row)),
        } for row in variant_rows.values()
            if (parent := asset_rows.get(row["asset_id"])) is not None
            and parent["project_id"] in (None, project_id)],
    }


def create_shot(episode_id: int, payload: ShotIn, project_id: int) -> ShotOut:
    summary = payload.summary.strip()
    if not summary:
        raise ContentOperationError(status_code=422, detail="镜头描述不能为空")
    with transaction():
        asset_ids = _checked_asset_ids(project_id, payload.asset_ids)
        # 顺序有讲究：先收敛形态（它会往 asset_ids 里补父资产），再落库。
        # 反过来的话"只勾了形态、没勾人"这条引用就进了库，而删除保护看不见它。
        variant_ids = _checked_variant_ids(project_id, payload.variant_ids, asset_ids)
        requirements = _checked_reference_requirements(payload.reference_requirements or [], asset_ids, variant_ids)
        row = shots.create(episode_id, summary, payload.prompt.strip(),
                           payload.duration, asset_ids, variant_ids,
                           reference_requirements=requirements, **_shot_form_fields(payload))
    # 回显带形态名字：新建那一行马上就会出现在分镜表里，界面不该先闪一下 #12
    return ShotOut.from_row(row, variant_labels=_variant_labels([dict(row)]).get(int(row["id"]), {}))


def _merge_shot_edit(current: ShotOut, payload: ShotIn | ShotPatchIn) -> ShotIn:
    if isinstance(payload, ShotPatchIn):
        fields = current.model_dump(include=set(ShotIn.model_fields))
        fields.update(payload.model_dump(exclude_unset=True, exclude={"expected_revision"}))
        try:
            return ShotIn.model_validate(fields)
        except ValidationError as exc:
            raise ContentOperationError(422, exc.errors()[0]["msg"]) from exc
    # 旧表单可能省略首尾帧，也可能回传截帧前的旧值。覆盖占用中的槽位须有版本依据。
    guarded = isinstance(payload, ShotUpdateIn) and payload.expected_revision is not None
    preserved = {}
    for key in ("first_frame_image", "last_frame_image"):
        saved = getattr(current, key)
        if key not in payload.model_fields_set:
            preserved[key] = saved
        elif saved and not guarded and saved != getattr(payload, key).strip():
            raise ContentOperationError(409, "镜头首尾帧已占用，请刷新后携带镜头版本再替换或清空")
    return payload.model_copy(update=preserved)


def update_shot(shot_id: int, payload: ShotIn | ShotPatchIn, project_id: int) -> ShotOut:
    """BEGIN IMMEDIATE 内检查版本、合并并保存，整镜和局部编辑共享业务校验。"""
    with transaction():
        row = shots.get(shot_id)
        if row is None:
            raise ContentOperationError(404, "镜头不存在")
        current = ShotOut.from_row(row)
        if isinstance(payload, (ShotUpdateIn, ShotPatchIn)):
            _check_shot_revision(current.revision, payload.expected_revision)
        edit = _merge_shot_edit(current, payload)
        if row["adopted_video_json"]:
            from composition.cuts import trim_window

            duration = json.loads(row["adopted_video_json"])["raw_duration_ms"]
            try:
                trim_window(edit.trim_in_ms, edit.trim_out_ms, duration, strict=True)
            except ValueError as exc:
                raise ContentOperationError(422, str(exc)) from exc
        summary = edit.summary.strip()
        if not summary:
            raise ContentOperationError(422, "镜头描述不能为空")
        asset_ids = _checked_asset_ids(project_id, edit.asset_ids)
        variant_ids = _checked_variant_ids(project_id, edit.variant_ids, asset_ids)
        omitted = payload.reference_requirements is None
        supplied = current.reference_requirements if omitted else edit.reference_requirements or []
        requirements = _checked_reference_requirements(supplied, asset_ids, variant_ids, allow_removed=omitted)
        fields = {"summary": summary, "prompt": edit.prompt.strip(), **_shot_form_fields(edit)}
        if isinstance(payload, ShotPatchIn):
            # 只规范化用户本次编辑的字段，保留旧稿中未改动的缩进和换行。
            for key in fields.keys() - payload.model_fields_set:
                fields[key] = getattr(current, key)
        row = shots.update(shot_id, duration=edit.duration, asset_ids=asset_ids, variant_ids=variant_ids,
                           reference_requirements=requirements, **fields)
    if row is None:
        raise ContentOperationError(status_code=404, detail="镜头不存在")
    return ShotOut.from_row(row, variant_labels=_variant_labels([dict(row)]).get(int(row["id"]), {}))


def delete_shot(shot_id: int) -> None:
    if not shots.delete(shot_id):
        raise ContentOperationError(status_code=404, detail="镜头不存在")


def reorder_shots(episode_id: int, payload: ShotReorderIn, *, asset_project_id: int | None = None) -> list[ShotOut]:
    """整集镜头重排：校验目标序列与当前分集全量镜头一致后，在事务内更新 seq。"""
    if episodes.get(episode_id) is None:
        raise ContentOperationError(status_code=404, detail="创作单元不存在")
    requested = [int(x) for x in payload.shot_ids]
    if len(set(requested)) != len(requested):
        raise ContentOperationError(status_code=422, detail="镜头顺序列表存在重复编号")
    with transaction():
        current = [int(r["id"]) for r in shots.list_by_episode(episode_id)]
        if payload.expected_shot_ids is not None and payload.expected_shot_ids != current:
            raise ContentOperationError(status_code=409, detail="镜头顺序或清单已变化，请核对最新顺序后重试")
        if len(requested) != len(current) or set(requested) != set(current):
            raise ContentOperationError(
                status_code=422,
                detail="镜头清单与当前分集不一致，请刷新后重试",
            )
        shots.reorder(episode_id, requested)
    return list_shots(episode_id, asset_project_id=asset_project_id)


def duplicate_shot(shot_id: int) -> ShotOut:
    """复制一镜并插入到原镜正后方。"""
    with transaction():
        row = shots.duplicate(shot_id)
    if row is None:
        raise ContentOperationError(status_code=404, detail="镜头不存在")
    return ShotOut.from_row(row, variant_labels=_variant_labels([dict(row)]).get(int(row["id"]), {}))


def list_assets(project_id: int, kind: str | None, scope: str,
                include_forms: bool = False) -> list[AssetOut]:
    """当前项目看得见的资产：自有 ＋ 全局池。scope 只要其中一半时传 project／global。"""
    if scope not in _ASSET_SCOPES:
        raise ContentOperationError(status_code=422,
                            detail=f"scope 只认 {'／'.join(_ASSET_SCOPES)}")
    items = [AssetOut.from_row(row) for row in assets.list_visible(project_id, kind, scope)]
    if include_forms:
        grouped: dict[int, list[AssetFormSummary]] = {a.id: [] for a in items}
        for row in variant_repo.library_forms(list(grouped)):
            grouped[row["asset_id"]].append(AssetFormSummary.from_row(row))
        for asset in items:
            asset.library_forms = grouped[asset.id]
    return items


def create_asset(project_id: int, payload: AssetIn) -> AssetOut:
    """登记资产。scope=global 时那个 project_id 只是操作上下文，行不属于任何项目。"""
    target = None if payload.scope == "global" else project_id
    name = payload.name.strip()
    if not name:
        raise ContentOperationError(status_code=422, detail="名称不能为空")
    if assets.exists_name(target, payload.kind, name):
        raise ContentOperationError(status_code=409,
                            detail="同一范围、同一类型里已经有这个名字，去合并而不是新建")
    clean_attrs = clean_appearance_attrs(payload.appearance_attrs, payload.kind)
    row = assets.create(target, payload.kind, name, payload.summary.strip(),
                        payload.consistency_prompt.strip(),
                        _clean_aliases(payload.aliases), clean_tags(payload.tags),
                        prop_dimensions=payload.prop_dimensions,
                        appearance_attrs=clean_attrs, consistency_prompt_en=payload.consistency_prompt_en,
                        consistency_prompt_en_source=payload.consistency_prompt_en_source)
    return AssetOut.from_row(row)


def get_asset(asset_id: int, source_project_id: int | None = None) -> AssetOut:
    result = AssetOut.from_row(assets.get(asset_id))
    if source_project_id is not None:
        if result.project_id not in (None, source_project_id):
            raise ContentOperationError(status_code=404, detail="项目中找不到这条资产")
        result.image_sources = [AssetImageSource(**row) for row in
                                asset_images.current_imports(asset_id, source_project_id)]
    return result


def update_asset(asset_id: int, payload: AssetIn, current) -> AssetOut:
    """整体提交：名称／类型／简介／提示词／别名／标签／范围一次改完。

    同一个字段不留第二个入口（指令 §4.1），所以这里不接受部分更新。
    **全局资产不能收回成某个项目的资产**：它可能正被好几个项目的镜头引用，
    挪进一个项目等于让其他引用悬空——那是数据损坏，不是"改归属"。
    项目 → 全局是放行的（管理员）：id 不变，原有引用照旧有效。
    """
    # 这里要的是**完整行**，不是 `ensure_asset` 那三列：弱版本闸要读 updated_at。
    # 多花一次 SELECT 比去改那个被九条路由共用的 SELECT 稳（同 `_asset_for` 的理由）。
    if payload.scope != "global" and current["project_id"] is None:
        raise ContentOperationError(status_code=409, detail="全局资产不能收回成单个项目的资产："
                                                          "它可能正被多个项目引用，收回会让引用悬空")
    name = payload.name.strip()
    if not name:
        raise ContentOperationError(status_code=422, detail="名称不能为空")
    # 弱版本闸：界面带回"我看过的那一版"的令牌。只在这次带了才判
    # （脚本与别的调用方不带＝行为不变），冲突回 409 而不是覆盖。
    # 令牌为什么不用 `updated_at` 本身：那一列精度只到**秒**，两人同一秒内先后保存
    # 时它一模一样，闸就成了摆设。见 `models.asset_version`。
    seen = (payload.seen_version or "").strip()
    now = asset_version(current)
    if seen and seen != now:
        raise ContentOperationError(
            status_code=409,
            detail="这条资产在你打开之后又被改过（库里这一版是 " + now + "）。"
                   "这次没有保存，你写的字还在界面上；"
                   "先刷新对一遍再决定要不要覆盖——确认要顶掉就留空这一格再保存一次")
    target = None if payload.scope == "global" else current["project_id"]
    if assets.exists_name(target, payload.kind, name, exclude_id=asset_id):
        raise ContentOperationError(status_code=409,
                            detail="同一范围、同一类型里已经有这个名字，去合并而不是新建")
    clean_attrs = clean_appearance_attrs(payload.appearance_attrs, payload.kind)
    english = payload.consistency_prompt_en.strip() if "consistency_prompt_en" in payload.model_fields_set else None
    source_provided = "consistency_prompt_en_source" in payload.model_fields_set
    english_changed = english is not None and english != current["consistency_prompt_en"]
    row = assets.update(asset_id, kind=payload.kind, name=name,
                        summary=payload.summary.strip(),
                        consistency_prompt=payload.consistency_prompt.strip(),
                        consistency_prompt_en=english,
                        consistency_prompt_en_source=payload.consistency_prompt_en_source,
                        prop_dimensions=(payload.prop_dimensions or {}) if "prop_dimensions" in payload.model_fields_set else None,
                        update_prompt_en_source=source_provided or english_changed,
                        aliases=_clean_aliases(payload.aliases),
                        tags=clean_tags(payload.tags), project_id=target,
                        appearance_attrs=clean_attrs)
    return AssetOut.from_row(row)


def set_asset_cover(asset_id: int, payload: AssetCoverIn) -> AssetOut:
    """设封面＝把那张图挪到数组第一位。不加 is_cover 列，顺序本身就是真相。"""
    row, moved = assets.set_cover(asset_id, payload.path)
    if row is None:
        raise ContentOperationError(status_code=404, detail="资产不存在")
    if not moved:
        raise ContentOperationError(status_code=404, detail="这张图不在该资产下")
    return AssetOut.from_row(row)


def asset_shots(asset_id: int, rows) -> list[AssetShotOut]:
    """哪些镜头引用了它，跨项目查得到——所以只回这个人看得见的那部分。

    不可见的直接过滤掉，不计数也不列（规格 01-2.2-R1：看不见就是不存在）。
    """
    # 这一镜用的是这条资产的哪个形态：一次查好再按 shot_id 分桶，
    # 不在上面那个循环里逐镜回库（引用清单最长可能几十条）。
    names: dict[int, list[str]] = {}
    for hit in variant_repo.referencing_shots(asset_id):
        names.setdefault(int(hit["shot_id"]), []).append(hit["variant_name"])
    out = []
    for row in rows:
        data = {k: row[k] for k in AssetShotOut.model_fields if k != "variant_names"}
        out.append(AssetShotOut(**data, variant_names=names.get(int(row["shot_id"]), [])))
    return out


def get_character_profile(row) -> AssetProfileOut:
    asset_id = row["id"]
    if row["kind"] != "character":
        # 明确说"这类资产没有档案这一层"，而不是回一份空档案让人以为数据丢了
        raise asset_studio.ProfileInvalid(
            f"只有人物资产有文字档案；这条是{ASSET_KINDS.get(row['kind'], row['kind'])}")
    data = profile_repo.get(asset_id)
    return AssetProfileOut(**data, version=profile_version(data))


def put_character_profile(asset_id: int, payload: AssetProfileIn) -> AssetProfileOut:
    # 令牌压的是"档案时间＋档案四段"（见 `models.profile_version`，那里写了为什么
    # 不含资产时间）。判在界面保存服务而不是 `save_profile` 里：save_profile 还被别处复用，
    # 把它改成"必须带令牌才能调"会连带挡住那些没有编辑界面的调用方。
    seen = (payload.seen_version or "").strip()
    current = profile_repo.get(asset_id)
    if seen and seen != profile_version(current):
        raise ContentOperationError(
            status_code=409,
            detail="这份人物档案在你打开之后又被改过。这次没有保存，"
                   "你写的字还在界面上；先刷新把最新的一份读进来对一遍，"
                   "确认要顶掉就留空这一格再保存一次")
    out = asset_studio.save_profile(asset_id, payload)
    return AssetProfileOut(**out, version=profile_version(out))


def list_variants(asset_id: int) -> list[VariantOut]:
    return [VariantOut.from_row(row) for row in variant_repo.list_by_asset(asset_id)]


def asset_row(asset_id: int):
    row = assets.get(asset_id)
    if row is None:
        raise ContentOperationError(404, "资产不存在")
    return row


def asset_reference_rows(asset_id: int):
    return assets.referencing_shots(asset_id)
