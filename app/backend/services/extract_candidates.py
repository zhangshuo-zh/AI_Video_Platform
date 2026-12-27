
from log import get_logger as _get_logger
from workspace import PathError

import access
import adapters
import extraction
import jobfiles
import json
import hashlib
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import defaultdict

from config import JOBS_DIR
from db import transaction
from dialogue import dialogue_line
from repositories.audio import clips
from models import ExtractAcceptIn, ExtractFileIn
from schemas.tokens import asset_version
from .jobs_pkg.local_results import register_local_result
from repositories.content import assets, episodes, shots, variants
from repositories.documents import documents as docs
from repositories.extraction import runs as extraction_runs
from repositories.jobs import jobs as job_repo

from ._text_jobs import _commit_text_job
from .doc_ai import adapt_text_params, resolve_text_job_cost, text_ai_route
from .documents import read_content
from .asset_matching import AssetIndex, asset_import_plan, resolve_asset_plan
from .errors import ExtractConflict, ExtractMissing

_audit_log = _get_logger(__name__)


def _extract_run_materialize(run, source: dict | Exception | None = None) -> bool:
    """Job 成功后把模型输出落成候选。只在第一次调用时写。

    为什么不放到 worker 里：worker 只认识"跑命令、落文件"，抽取的 JSON 形状
    与字段白名单是业务知识；把它塞进执行壳会让两个进程互相依赖。
    这里做也没关系——GET 是幂等的，materialized_at 一写就不会重复。
    """
    if run["status"] != "pending":
        return False
    if run["job_status"] != "succeeded":
        # 只认**已经停下来**的终态。queued/starting/running/cancel_requested
        # 那几档要原样 return——作业还在飞，抽取页显示"抽取中"是对的。
        # 原来连 needs_attention 也没格子：作业早停下来等人核对了，这一行还是
        # 直接 return，于是运行永远挂在 pending，界面上一直"抽取中"，
        # 而错误被吞得干干净净。status 的取值只有 pending|done|failed|parse_failed
        # （0017 的 CHECK），"待核对"没有自己的格子，那就落成 failed 并把真实原因
        # 写进去——失败的原因原话比一个猜出来的状态有用。
        if run["job_status"] in ("failed", "cancelled"):
            extraction_runs.finish_pending(run["id"], "failed",
                                           run["error_message"] or "作业没有成功结束")
        elif run["job_status"] == "needs_attention":
            extraction_runs.finish_pending(
                run["id"], "failed",
                "作业停在「待核对」：产物在，但还没人签。抽取候选只在作业成功结束时落，"
                "先去那一格核对完，再重新发起一次抽取。")
        else:
            return False
        return True
    job = job_repo.get(run["job_id"])
    if job is None:
        extraction_runs.finish_pending(run["id"], "failed", "找不到对应的作业")
        return True
    try:
        path = jobfiles.artifact_at(job["result_paths_json"], 0)
        if path is None:
            raise extraction.ExtractInvalid("作业成功了，但没有可读的结果文件")
        raw = path.read_text(encoding="utf-8")
        items, note = extraction.parse_output(_extraction_content(run, source), raw)
    except (OSError, UnicodeError, PathError, extraction.ExtractInvalid) as exc:
        extraction_runs.finish_pending(run["id"], "parse_failed", str(exc)[:500])
        return True
    extraction_runs.finish_pending(run["id"], "done", note, items)
    return True




def _extraction_content(run, source: dict | Exception | None = None) -> str:
    """物化解析要做原文证据校验，所以必须把抽的那一版正文读回来。

    文档删了就无法校验证据，按 parse_failed 处理；不拿"标题相同"的别份正文顶替。
    """
    if source is None:
        source = _read_extraction_source(run if run["rel_path"] is not None else None)
    if isinstance(source, Exception):
        raise source
    data = source
    if data["version"] != run["base_version"]:
        raise extraction.ExtractInvalid(
            "文档在抽取之后被改过，旧证据无法逐字核对；请重新抽取")
    return data["content"]




def _current_source(doc, version: str) -> dict:
    source = _read_extraction_source(doc)
    if isinstance(source, Exception):
        raise ExtractConflict("原文档已删除或无法读取，不能再按这条证据入库")
    if source["version"] != version:
        raise ExtractConflict("文档在抽取之后被改过，旧证据不能再用；请重新抽取")
    return source


def extraction_import_file(doc, payload: ExtractFileIn, uid: int):
    """把已有拆解送进同一候选区。载入本身不创建资产或分镜，也不向模型发起请求。"""
    raw = payload.raw.encode("utf-8")
    if len(raw) > 1024 * 1024:
        raise extraction.ExtractInvalid("拆解文件最大为 1 MiB")
    source = _current_source(doc, payload.base_version)
    try:
        items, note = extraction.parse_output(source["content"], payload.raw)
        json.dumps(items, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (RecursionError, OverflowError, UnicodeError, ValueError) as exc:
        raise extraction.ExtractInvalid("拆解文件的层级、数值或字符无效") from exc
    if not items:
        raise extraction.ExtractInvalid("没有能对上本文的候选，请核对原稿和每条 evidence.quote")
    digest = hashlib.sha256(raw).hexdigest()
    version = source["version"]
    key = hashlib.sha256(f"{uid}:{doc['id']}:{version}:{digest}".encode()).hexdigest()

    def recheck():
        current = docs.get(doc["id"])
        if current is None:
            raise ExtractConflict("原稿已删除，请重新打开")
        _current_source(current, version)
        if current["episode_id"] != doc["episode_id"] or current["project_id"] != doc["project_id"]:
            raise ExtractConflict("文档归属有变，请重新打开")

    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=JOBS_DIR, prefix=".extract-") as tmp:
        path = Path(tmp) / "original.json"
        path.write_bytes(raw)
        with register_local_result(
            project_id=doc["project_id"], episode_id=doc["episode_id"], uid=uid, capability="text",
            staged=path, params={"sha256": digest, "doc_id": doc["id"], "operation": "extract-import"},
            key=f"extract-file:{key}", source_version=version, prompt_snapshot="载入本地拆解 JSON",
            validate=recheck,
        ) as jid:
            found = extraction_runs.by_job(jid)
            if found:
                return found, True
            row = extraction_runs.create_run(
                project_id=doc["project_id"], doc_id=doc["id"], job_id=jid, created_by=uid,
                doc_title=doc["title"], base_version=version, content_hash=version,
                model_code="local-json", prompt_version=extraction.PROMPT_VERSION,
            )
            extraction_runs.insert_items(row["id"], items)
            extraction_runs.set_status(row["id"], "done", "本地拆解 · " + note, materialized=True)
            return extraction_runs.get_run(row["id"]), False


def extraction_submit(doc, payload, created_by: int | None) -> dict:
    """把一次抽取落成 text Job，24 小时内同文同模型同提示词同要求直接复用。"""
    data = read_content(doc)
    inst_clean = (payload.instruction or "").strip()[:2000]
    inst_hash = extraction.instruction_hash(inst_clean)
    prompt, raw_params = extraction.build_prompt(doc["title"], data["content"],
                                                 inst_clean)
    # 按次选中的 provider/model 真正参与路由：计价、健康与落库的
    # provider_code/model_code 都认这一份，而不是只改弹窗显示。
    route = text_ai_route(probe_service=True,
                          provider=getattr(payload, "provider", None),
                          model=getattr(payload, "model", None))
    if route["health_state"] != "ok":
        raise extraction.ExtractInvalid(f"文本 provider 现在不可用：{route['health_detail']}")
    cost, user_confirmed_cloud = resolve_text_job_cost(
        route, payload, created_by, err_cls=extraction.ExtractInvalid)
    params = adapt_text_params(route["model"], raw_params)
    errors = adapters.validate_params(route["adapter"], route["model"].code, params)
    if errors:
        raise extraction.ExtractInvalid("；".join(errors))

    def find_recent():
        return extraction_runs.find_recent(
            doc["id"], data["version"], route["model"].code,
            extraction.PROMPT_VERSION, inst_hash)

    def create_run(job_id: int):
        return extraction_runs.create_run(
            project_id=doc["project_id"], doc_id=doc["id"], job_id=job_id,
            doc_title=doc["title"], base_version=data["version"],
            content_hash=data["version"], model_code=route["model"].code,
            prompt_version=extraction.PROMPT_VERSION, created_by=created_by,
            instruction=inst_clean, instruction_hash=inst_hash)

    refs = [{
        "operation": "extract",
        "doc_id": doc["id"],
        "doc_title": doc["title"],
        "base_version": data["version"],
        "prompt_version": extraction.PROMPT_VERSION,
        "instruction_hash": inst_hash,
    }]
    run, deduped = _commit_text_job(
        doc["project_id"], doc["episode_id"], route=route, prompt=prompt, params=params,
        refs=refs, cost=cost, user_confirmed_cloud=user_confirmed_cloud, created_by=created_by,
        find_existing=None if getattr(payload, "force", False) else find_recent,
        link_job=create_run,
    )
    return {"run": run, "deduped": deduped}




_STATUS_LABELS = {
    "pending": "抽取中", "done": "候选已生成",
    "failed": "抽取失败", "parse_failed": "输出无法解析",
}


_ITEM_LABELS = {"pending": "待处理", "accepted": "已入库",
                "merged": "已合并", "rejected": "已驳回"}




def _read_extraction_source(doc) -> dict | Exception:
    if doc is None:
        return extraction.ExtractInvalid("原文档已删除，无法校验候选证据")
    try:
        return read_content(doc)
    except (OSError, UnicodeError, PathError) as exc:
        _audit_log.debug("extraction_view_fallback error=%s", type(exc).__name__)
        # 物化路径需要具体原因；历史摘要仍可在缺失正文时显示。
        return exc


def extraction_views(runs, doc=None) -> list[dict]:
    """同一份正文在本次请求内只读取一次，处理完该文档全部运行即可释放正文。"""
    groups = defaultdict(list)
    for run in runs:
        groups[run["doc_id"]].append(run)
    versions = {}
    changed = []
    for doc_id, group in groups.items():
        source_doc = doc if doc is not None else group[0]
        source = _read_extraction_source(source_doc if source_doc["rel_path"] is not None else None)
        versions[doc_id] = source["version"] if isinstance(source, dict) else ""
        for run in group:
            if _extract_run_materialize(run, source):
                changed.append(run["id"])
    updated = extraction_runs.get_many(changed)
    counts = extraction_runs.counts_many([run["id"] for run in runs])
    return [_extraction_summary(updated.get(run["id"], run), versions[run["doc_id"]], counts[run["id"]])
            for run in runs]


def extraction_view(run, doc=None) -> dict:
    return extraction_views([run], doc)[0]


def _extraction_summary(run, current: str, counts: dict) -> dict:
    return {
        "id": run["id"], "project_id": run["project_id"], "doc_id": run["doc_id"],
        "doc_title": run["doc_title"], "job_id": run["job_id"],
        "status": run["status"], "status_label": _STATUS_LABELS.get(run["status"], run["status"]),
        "model_code": run["model_code"], "prompt_version": run["prompt_version"],
        "base_version": run["base_version"], "current_version": current,
        "stale": bool(current and current != run["base_version"]),
        "note": run["note"],
        "counts": counts,
        "cost_micros": run["cost_micros"], "currency": run["currency"],
        "billable_status": run["billable_status"] or "",
        "error_code": run["error_code"], "error_message": run["error_message"],
        "created_at": run["created_at"],
    }




def extraction_item_view(row) -> dict:
    try:
        payload = json.loads(row["payload"] or "{}")
    except ValueError:
        payload = {}
    try:
        evidence = json.loads(row["evidence"] or "{}")
    except ValueError:
        evidence = {}
    return {
        "id": row["id"], "run_id": row["run_id"], "kind": row["kind"],
        "kind_label": extraction.KIND_LABELS.get(row["kind"], row["kind"]),
        "payload": payload, "confidence": row["confidence"], "evidence": evidence,
        "status": row["status"],
        "status_label": _ITEM_LABELS.get(row["status"], row["status"]),
        "asset_id": row["asset_id"], "decided_by_name": row["decided_by_name"] or "",
        "decided_at": row["decided_at"],
    }




def extraction_items(run, kind: str | None = None, status: str | None = None) -> list[dict]:
    _extract_run_materialize(run)
    run_id = run["id"]
    return [extraction_item_view(row)
            for row in extraction_runs.items(run_id, kind, status)]




def _load_extract_item(item_id: int, user, need: str = "write"):
    row = extraction_runs.get_item(item_id)
    if row is None:
        raise ExtractMissing("候选不存在")
    run = extraction_runs.get_run(row["run_id"])
    if run is None:
        raise ExtractMissing("候选不存在")
    access.ensure(user, run["project_id"], need)
    return row, run




def _candidate_fields(item, overrides) -> tuple[str, str, str, list[str], list[str]]:
    try:
        payload = json.loads(item["payload"] or "{}")
    except ValueError:
        payload = {}
    if item["kind"] == "character":
        summary = "；".join(x for x in (payload.get("role"), payload.get("appearance"),
                                       payload.get("personality")) if x)
    elif item["kind"] == "scene":
        summary = "；".join(x for x in (payload.get("time_of_day"), payload.get("weather"),
                                       payload.get("description")) if x)
    else:
        summary = payload.get("description", "")
    summary = summary or payload.get("summary") or ""
    prompt = payload.get("suggested_prompt") or payload.get("consistency_prompt") or ""
    aliases = payload.get("aliases") or []
    name = (overrides.name if overrides.name is not None else payload.get("name") or "").strip()
    if overrides.summary is not None:
        summary = overrides.summary.strip()
    if overrides.consistency_prompt is not None:
        prompt = overrides.consistency_prompt.strip()
    if overrides.aliases is not None:
        aliases = overrides.aliases
    return name, summary, prompt, list(aliases), list(overrides.tags or [])




def _check_target_version(target, seen_version: str) -> None:
    if seen_version and asset_version(target) != seen_version:
        raise ExtractConflict("目标资产已有变化，请刷新后重新核对")


def _check_quote(row, content: str) -> None:
    """旧候选也必须有可逐字核对的原文，不能仅靠版本相同就确认。"""
    try:
        evidence = json.loads(row["evidence"] or "{}")
    except ValueError:
        evidence = {}
    quote = evidence.get("quote") if isinstance(evidence, dict) else None
    if not isinstance(quote, str) or not quote.strip() or quote not in content:
        raise ExtractConflict("这条候选缺少可核对的原文证据，请重新提取")


@transaction()
def extraction_accept(item_id: int, overrides, user) -> dict:
    """确认一条候选：从暂存表落成 asset。镜头候选走导出，不在这里入库。"""
    row, run = _load_extract_item(item_id, user, "write")
    if row["kind"] == "shot":
        raise extraction.ExtractInvalid("镜头候选只导出 Markdown，不入资产库")
    if row["status"] != "pending":
        raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    doc = docs.get(run["doc_id"]) if run["doc_id"] else None
    original = _current_source(doc, run["base_version"])
    if overrides.variant_asset_id is not None or overrides.variant_name is not None:
        target_id = overrides.variant_asset_id
        variant_name = (overrides.variant_name or "").strip()
        if row["kind"] != "character" or target_id is None or not variant_name:
            raise extraction.ExtractInvalid("请为角色候选选择目标角色并填写形态名称")
        target = access.ensure_asset(target_id, user, "write")
        if target["project_id"] not in (None, run["project_id"]):
            raise ExtractMissing("目标资产不存在")
        full_target = assets.get(target_id)
        if full_target is None or full_target["kind"] != "character":
            raise extraction.ExtractInvalid("请选择角色资产")
        _check_target_version(full_target, overrides.seen_version)
        _check_quote(row, original["content"])
        if variants.exists_name(target_id, "outfit", variant_name):
            raise ExtractConflict("已存在同名服饰形态")
        payload = json.loads(row["payload"] or "{}")
        prompt = overrides.consistency_prompt
        if prompt is None:
            prompt = (payload.get("suggested_prompt") or payload.get("consistency_prompt")
                      or payload.get("appearance") or "")
        variant = variants.create(asset_id=target_id, variant_type="outfit",
                                  name=variant_name, prompt=prompt.strip())
        if not extraction_runs.decide(item_id, "accepted", user["id"], target_id):
            raise ExtractConflict("这条候选已经处理过了，刷新后再看")
        return {"item": extraction_runs.get_item(item_id), "asset": assets.get(target_id),
                "variant_id": variant["id"]}

    return _create_asset_candidate(row, run, overrides, user, original["content"])


def _check_visible_names(row, project_id: int, name: str, aliases: list[str]) -> None:
    def key(word):
        return "".join(unicodedata.normalize("NFKC", word).split()).casefold() if isinstance(word, str) else ""

    payload = json.loads(row["payload"] or "{}")
    terms = {key(word) for word in [name, *aliases, payload.get("identity_name")]}
    terms.discard("")
    for target in extraction_runs.visible_names(project_id, row["kind"]):
        if any(key(word) in terms for word in [target["name"], *json.loads(target["aliases"] or "[]")]):
            raise ExtractConflict("项目或全局库已有同名或别名相符的资产，请单独核对后处理")


def _create_asset_candidate(row, run, overrides, user, content: str) -> dict:
    _check_quote(row, content)
    name, summary, prompt, aliases, tags = _candidate_fields(row, overrides)
    if not name:
        raise extraction.ExtractInvalid("资产名不能为空")
    if len(name) > 60:
        raise extraction.ExtractInvalid("资产名最多 60 字")
    with transaction():
        if overrides.skip_existing:
            _check_visible_names(row, run["project_id"], name, aliases)
        if assets.exists_name(run["project_id"], row["kind"], name):
            raise ExtractConflict(f"同一范围、同一类型里已经有这个名字「{name}」，请用合并")
        asset = assets.create(run["project_id"], row["kind"], name, summary, prompt,
                              aliases, tags)
        if not extraction_runs.decide(row["id"], "accepted", user["id"], asset["id"]):
            raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    return {"item": extraction_runs.get_item(row["id"]), "asset": asset}




@transaction()
def extraction_merge(item_id: int, asset_id: int, user, *, seen_version: str = "") -> dict:
    """把候选并进已有资产：别名、简介与提示词只补空，不覆盖人已经写的。"""
    access.ensure_asset(asset_id, user, "write")
    row, run = _load_extract_item(item_id, user, "write")
    if row["kind"] == "shot":
        raise extraction.ExtractInvalid("镜头候选只导出 Markdown，不入资产库")
    if row["status"] != "pending":
        raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    original = _current_source(docs.get(run["doc_id"]) if run["doc_id"] else None, run["base_version"])
    target = assets.get(asset_id)
    if target is None or (target["project_id"] not in (None, run["project_id"])):
        raise ExtractMissing("目标资产不存在")
    if target["kind"] != row["kind"]:
        raise extraction.ExtractInvalid("候选类型与目标资产类型不一致")
    _check_target_version(target, seen_version)
    _check_quote(row, original["content"])
    try:
        payload = json.loads(row["payload"] or "{}")
    except ValueError:
        payload = {}
    aliases = json.loads(target["aliases"] or "[]")
    for name in [payload.get("name"), *(payload.get("aliases") or [])]:
        if name and name != target["name"] and name not in aliases:
            aliases.append(name)
    if row["kind"] == "character":
        extra = "；".join(x for x in (payload.get("appearance"),
                                     payload.get("personality")) if x)
    else:
        extra = payload.get("description", "")
    summary = target["summary"] or extra or payload.get("summary") or ""
    prompt = (target["consistency_prompt"] or payload.get("suggested_prompt")
              or payload.get("consistency_prompt") or "")
    tags = json.loads(target["tags"] or "[]") if "tags" in target.keys() else []
    assets.update(target["id"], kind=target["kind"], name=target["name"],
                  summary=summary, consistency_prompt=prompt, aliases=aliases,
                  tags=tags, project_id=target["project_id"])
    if not extraction_runs.decide(row["id"], "merged", user["id"], target["id"]):
        raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    return {"item": extraction_runs.get_item(row["id"]), "asset": assets.get(target["id"])}




@transaction()
def extraction_reject(item_id: int, reason: str, user) -> dict:
    row, _run = _load_extract_item(item_id, user, "write")
    if row["status"] != "pending":
        raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    if not extraction_runs.decide(row["id"], "rejected", user["id"]):
        raise ExtractConflict("这条候选已经处理过了，刷新后再看")
    return {"item": extraction_runs.get_item(row["id"]), "reason": reason}


def extraction_import_shots(run_id: int, payload, user: dict) -> dict:
    """将抽取出的镜头候选一键落库到 shot 表（自动匹配项目资产并保持幂等）。"""
    run = extraction_runs.get_run(run_id)
    if run is None:
        raise ExtractMissing("抽取任务不存在")
    project_id = int(run["project_id"])
    access.ensure(user, project_id, "write")
    _extract_run_materialize(run)

    with transaction():
        fresh = extraction_runs.get_run(run_id)
        if not fresh or fresh["project_id"] != project_id:
            raise ExtractMissing("抽取任务不存在")
        doc = docs.get(fresh["doc_id"]) if fresh["doc_id"] else None
        content = None
        # 早期离线候选无文档及 sha256 版本。按正文生成的候选在删稿后仍须阻断。
        if fresh["doc_id"] or fresh["base_version"].startswith("sha256:"):
            content = _current_source(doc, fresh["base_version"])["content"]
            if fresh["status"] != "done":
                raise ExtractConflict("这次抽取还没有可用的候选")
        episode_id = _target_episode(project_id, doc, payload.episode_id)
        selected = None if payload.item_ids is None else set(payload.item_ids)
        matched, speaker_ids = resolve_asset_plan(asset_import_plan(run_id, project_id, payload), payload)
        created = []
        new_ids = {}
        if payload.asset_item_ids:
            entries = {r["id"]: r for r in extraction_runs.items(run_id)}
            request_ids = list(dict.fromkeys(payload.asset_item_ids))
            if content is None or not any(r["kind"] == "shot" and r["status"] == "pending"
                                  and (selected is None or r["id"] in selected) for r in entries.values()):
                raise ExtractConflict("请至少选一条本批待导入镜头，并核对最新状态")
            for item_id in request_ids:
                row = entries.get(item_id)
                if not row or row["kind"] == "shot" or row["status"] != "pending":
                    raise ExtractConflict("所选资产不属于本批待处理候选，请刷新后重选")
                result = _create_asset_candidate(row, fresh, ExtractAcceptIn(), user, content)
                created.append(result["asset"]["id"])
                new_ids[-item_id] = result["asset"]["id"]
        result = _import_shot_candidates(run_id, project_id, episode_id, selected, int(user["id"]),
                                         content=content, include_dialogue=payload.include_dialogue,
                                         matched=matched, new_ids=new_ids, speaker_ids=speaker_ids)
        if created and not result["created_shot_ids"]:
            raise ExtractConflict("所选镜头均已存在，资产也未写入，请核对分镜表")
        result["created_asset_ids"] = created
        return result


def _target_episode(project_id: int, doc, requested: int | None) -> int:
    if doc is not None and doc["episode_id"] is not None:
        if requested is not None and requested != doc["episode_id"]:
            raise ExtractConflict("文档所属分集与目标不符，请重新打开")
        requested = doc["episode_id"]
    if requested is not None:
        ep = episodes.get(requested)
        if not ep or ep["project_id"] != project_id:
            raise extraction.ExtractInvalid("目标创作单元不存在或不属于该项目")
        return int(ep["id"])
    rows = episodes.list_by_project(project_id)
    if not rows:
        raise extraction.ExtractInvalid("项目中尚无创作单元，请先新建或指定创作单元")
    if len(rows) > 1:
        raise extraction.ExtractInvalid("这份文档由多集共用，请指定目标分集")
    return int(rows[0]["id"])


def _import_shot_candidates(run_id: int, project_id: int, episode_id: int,
                            selected_ids: set[int] | None, user_id: int, *, include_dialogue: bool,
                            content: str | None, matched: dict, new_ids: dict, speaker_ids: dict) -> dict:
    visible_assets = assets.list_visible(project_id)
    characters = {a["id"]: a["name"] for a in visible_assets if a["kind"] == "character"}
    characters_index = AssetIndex(a for a in visible_assets if a["kind"] == "character")
    dialogue_clip_ids: list[int] = []

    existing = shots.list_by_episode(episode_id)
    existing_pairs = {
        (str(s["summary"] or "").strip(), str(s["prompt"] or "").strip())
        for s in existing
    }
    existing_summaries = {str(s["summary"] or "").strip() for s in existing}

    raw_items = extraction_runs.items(run_id, kind="shot")
    if selected_ids is not None:
        raw_items = [row for row in raw_items if row["id"] in selected_ids]

    def _sort_key(row) -> tuple[int, int]:
        try:
            idx = int((json.loads(row["payload"] or "{}")).get("index") or 0)
        except (TypeError, ValueError):
            idx = 0
        return (idx, int(row["id"]))

    created_shot_ids: list[int] = []
    skipped_item_ids: list[int] = []
    matched_assets = 0

    for row in sorted(raw_items, key=_sort_key):
        item_id = int(row["id"])
        if row["status"] not in ("pending", "accepted"):
            skipped_item_ids.append(item_id)
            continue
        try:
            p = json.loads(row["payload"] or "{}")
        except ValueError:
            p = {}
        summary = str(p.get("summary") or "").strip()[:500]
        if not summary:
            skipped_item_ids.append(item_id)
            continue

        dialogue = [str(d).strip() for d in (p.get("dialogue") or []) if str(d).strip()]
        prompt_parts = [
            str(p.get("scene") or "").strip(),
            summary,
            (f"对白：{' / '.join(dialogue)}" if dialogue else ""),
        ]
        prompt = "，".join([part for part in prompt_parts if part])[:2000]

        if (summary, prompt) in existing_pairs or (
            row["status"] == "accepted" and summary in existing_summaries
        ):
            skipped_item_ids.append(item_id)
            continue

        if content is not None:
            _check_quote(row, content)
        matched_ids = [new_ids.get(i, i) for i in matched.get(item_id, [])]

        try:
            dur = float(p.get("duration_hint") or 5.0)
        except (TypeError, ValueError):
            dur = 5.0
        dur = min(60.0, max(0.5, dur))

        shot_row = shots.create(
            episode_id,
            summary,
            prompt,
            dur,
            matched_ids,
            shot_size=str(p.get("shot_size") or "").strip()[:40],
            camera_move=str(p.get("camera_move") or "").strip()[:40],
        )
        if row["status"] == "pending":
            extraction_runs.decide(item_id, "accepted", user_id, None)
        created_shot_ids.append(int(shot_row["id"]))
        if include_dialogue:
            speakers = [characters[aid] for aid in matched_ids if aid in characters]
            for line in dialogue:
                part = dialogue_line(line, characters_index.words, speakers, explicit=True)
                if part:
                    speaker, text = part
                    # 同镜两人共用别名，按该句的明确选择落名，不能在整镜角色中二次猜测。
                    selected = speaker_ids.get((item_id, speaker.lower()))
                    if selected is not None:
                        speaker = characters[new_ids.get(selected, selected)]
                    clip = clips.create(project_id=project_id, episode_id=episode_id, shot_id=shot_row["id"],
                                        kind="dialogue", speaker=speaker, text=text, created_by=user_id)
                    dialogue_clip_ids.append(clip["id"])
        existing_pairs.add((summary, prompt))
        existing_summaries.add(summary)
        matched_assets += len(matched_ids)

    return {
        "run_id": run_id,
        "episode_id": episode_id,
        "created_shot_ids": created_shot_ids,
        "skipped_item_ids": skipped_item_ids,
        "matched_assets": matched_assets,
        "dialogue_clip_ids": dialogue_clip_ids,
    }
