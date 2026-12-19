"""按实际传给执行器的媒体和镜头创作依据判断变化。剪辑与分镜备注单独处理。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from config import FILES_DIR, JOBS_DIR
from file_state import file_sha256
from paths import resolve_within
from runners_pkg.inputs import _resolve_input_image
from runners_pkg.protocol import RunnerUnavailable


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def creative_inputs(shot, assets, variants) -> dict:
    def refs(field, rows, prompt):
        return {str(aid): digest([rows[aid]["name"], rows[aid][prompt]]) if aid in rows else None
                for aid in json.loads(shot[field] or "[]")}

    return {"分镜内容": digest(shot["summary"]), "提示词": digest(shot["prompt"]),
            "计划时长": round(shot["duration"], 3),
            "资产": refs("asset_ids", assets, "consistency_prompt"),
            "形态": refs("variant_ids", variants, "prompt")}


def _relative(value: str) -> str:
    for prefix in ("/api/files/", "/files/", "files/"):
        if value.startswith(prefix):
            return value[len(prefix):]
    path = Path(value)
    if path.is_absolute() and path.is_relative_to(FILES_DIR.resolve()):
        return path.relative_to(FILES_DIR.resolve()).as_posix()
    return value


def _members(path: str, shot, assets, variants):
    from .source import shot_asset_ids, shot_variant_ids

    forms = shot_variant_ids(shot)
    owners = shot_asset_ids(shot) | {variants[k]["asset_id"] for k in forms if k in variants}
    return sorted(f"{kind}#{key}" for ids, rows, kind in ((owners, assets, "资产"), (forms, variants, "形态"))
                  for key in ids if key in rows and path in json.loads(rows[key]["ref_images"] or "[]"))


def snapshot(shot, project_id, params, *, imported=False) -> str:
    from .source import load_shot_references

    assets, variants = load_shot_references([shot], project_id)
    images = []
    for key, field in (("image", "first_frame_image"), ("last_frame_image", "last_frame_image"),
                       ("image2", None), ("image3", None), ("source_image", "first_frame_image")):
        if key == "source_image" and str(params.get("source_video") or "").strip():
            continue
        raw = params.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        item: dict = {"key": key}
        try:
            # 此时还没有作业号。只接受可证明归属的项目文件或已有作业产物。
            target = _resolve_input_image(raw, {"project_id": project_id, "id": 0})
            files = target.is_relative_to(FILES_DIR.resolve())
            path = target.relative_to((FILES_DIR if files else JOBS_DIR).resolve()).as_posix()
            item.update(root="files" if files else "jobs", path=path, sha256=file_sha256(target))
            if files:
                if field and _relative(shot[field] or "") == path:
                    item["field"] = field
                item["members"] = _members(path, shot, assets, variants)
        except (OSError, ValueError, RuntimeError, RunnerUnavailable):
            # 没有证据不能推定使用了分镜里的某一帧。实际可用性仍由执行器校验。
            item["unknown"] = True
        images.append(item)
    return json.dumps({"schema": 1, "imported": imported, "images": images,
                       "creative": creative_inputs(shot, assets, variants)}, ensure_ascii=False)


def _current_image(item, *, verify=False):
    root = FILES_DIR if item["root"] == "files" else JOBS_DIR
    try:
        path = resolve_within(root.resolve(), item["path"])
        return file_sha256(path, verify=verify) if path else None
    except (OSError, ValueError, RuntimeError):
        return None


def verify_images(job, params):
    """执行前复查输入，避免用排队期间被顶替的文件生成。"""
    raw = job["source_inputs_json"] if "source_inputs_json" in job.keys() else None
    if raw:
        for item in json.loads(raw)["images"]:
            if item.get("unknown"):
                continue
            path = _resolve_input_image(params[item["key"]], dict(job))
            root = FILES_DIR if item["root"] == "files" else JOBS_DIR
            if path != root.resolve() / item["path"] or _current_image(item, verify=True) != item["sha256"]:
                raise RunnerUnavailable("生成输入图片已变动，请核对后重新提交")


def inspect_source(job, shot, assets=None, variants=None) -> dict:
    from .source import load_shot_references, shot_source_version

    if assets is None or variants is None:
        assets, variants = load_shot_references([shot], None)
    raw = job["source_inputs_json"] if "source_inputs_json" in job.keys() else None
    prior = json.loads(raw) if raw else {}
    changes: list[str] = []
    evidence = []
    current: dict
    unknown = not prior
    if not prior:
        current = {"legacy": shot_source_version(shot, assets, variants)}
        if job["source_version"] and current["legacy"] != job["source_version"]:
            changes.append("旧版分镜或资产")
    else:
        current = creative_inputs(shot, assets, variants)
        for label, old in prior["creative"].items():
            if old == current[label]:
                continue
            if isinstance(old, dict):
                changes.extend(f"{label} #{k}" for k in sorted(old.keys() | current[label].keys())
                               if old.get(k) != current[label].get(k) or (k in old) != (k in current[label]))
            else:
                changes.append(label)
        current["images"] = []
        for item in prior["images"]:
            if item.get("unknown"):
                unknown = True
                continue
            field = item.get("field")
            label = ("首帧" if field == "first_frame_image" else "尾帧") if field else "参考图"
            if item.get("key") in ("image2", "image3"):
                label = "参考图 " + item["key"][-1]
            value = _relative(shot[field] or "") if field else item["path"]
            sha = _current_image(item)
            # 只对提交时真正用过的挂接关系负责，不因其他参考图增删而失效。
            links = item.get("members", [])
            missing = sorted(set(links).difference(_members(item["path"], shot, assets, variants))) if links else []
            changed = bool(missing or value != item["path"] or sha != item["sha256"])
            if changed:
                changes.append(label + ("（已换图）" if value != item["path"] else
                                        "（已移除）" if missing or not sha else "（内容变化）"))
            evidence.append({"label": label, "sha256": item["sha256"], "changed": changed,
                             "members": item.get("members", [])})
            replacement = (_current_image({"root": "files", "path": value})
                           if field and value and value != item["path"] else None)
            current["images"].append([value, sha, missing, replacement])
    if unknown:
        # 无法还原生成时的用图。用户核对后再改首尾帧，需重新确认，不能据此推定过期。
        current["unverified_frames"] = [shot[k] for k in ("first_frame_image", "last_frame_image")]
    return {"changes": changes, "unknown": unknown, "fingerprint": digest(current),
            "evidence": evidence, "imported": bool(prior.get("imported"))}


def source_action(job, report, state=None):
    from services.artifact_state import load_artifact_states, matches_selection

    raw = job["source_action_json"] if "source_action_json" in job.keys() else None
    if not raw:
        return None
    saved = json.loads(raw)
    if saved["fingerprint"] != report["fingerprint"]:
        return None
    jid = job["id"] if "id" in job.keys() else job["media_id"]
    if state is None:
        from repositories.jobs import jobs

        row = jobs.get(jid)
        if row is None:
            return None
        state = load_artifact_states([row])[jid]
    if saved["action"] == "reuse":
        return saved if matches_selection(state, saved["selection"], jid) else None
    return saved if saved["selection"]["artifact_version"] == state.version else None
