"""把可移植模块与当前镜头绑定。只预览，不调度、签字或修改镜头。"""
import json
from copy import deepcopy
from hashlib import sha256

import adapters
import motion_library
from repositories.audio import clips
from repositories.content import shots
from repositories.jobs import jobs
from runners_pkg.inputs import _resolve_input_image
from runners_pkg.protocol import RunnerUnavailable
from schemas.shot_workflows import SHOT_WORKFLOW_MODELS, SHOT_WORKFLOW_SOURCES, SHOT_WORKFLOW_STYLES, ShotWorkflowPreview
from services.artifact_state import load_artifact_states
from services.jobs_pkg.source import load_shot_references
from services.production_pkg.video_budget import ltx_template
from shot_generation import has_dialogue, recommend


def bindings(project_id, shot_id):
    row_shot = shots.get(shot_id)
    if row_shot is None:
        raise ValueError("镜头已删除")
    shot = dict(row_shot)
    assets, variants = load_shot_references([shot], project_id)
    images: dict[str, dict] = {}
    words: dict[str, list] = {"character": [], "scene": [], "prop": []}

    def add(key, title, path, **extra):
        if path:
            images[key] = dict(title=title, path=path, **extra)

    add("first", "本镜首帧", shot["first_frame_image"])
    add("last", "本镜尾帧", shot["last_frame_image"])
    for rows, field in ((assets, "consistency_prompt"), (variants, "prompt")):
        for _, row in sorted(rows.items()):
            owner = row if rows is assets else assets.get(row["asset_id"])
            if owner is None or owner["kind"] not in words:
                continue
            kind = owner["kind"]
            words[kind].append(" ".join(filter(None, (row["name"], row[field]))))
            for i, path in enumerate(json.loads(row["ref_images"] or "[]"), 1):
                key = "ref-" + sha256(path.encode()).hexdigest()[:24]
                add(key, f"{row['name']} · 图 {i}", path)
                if kind not in images and key in images:
                    images[kind] = images[key]

    candidates = [row for row in jobs.approved_shot_candidates(project_id, shot_id) if row["capability"] == "image"]
    states = load_artifact_states(candidates, project_id=project_id)
    for row in sorted(candidates, key=lambda x: (str(x["finished_at"]), x["id"]), reverse=True):
        state = states[row["id"]]
        if state.approved and state.sign is not None:
            token = "ref-" + sha256(f"{row['id']}/{state.version}/{state.media_index}/{state.sign['id']}".encode()).hexdigest()[:24]
            add(token, f"已通过关键帧 #{row['id']}", state.media_path,
                job_id=row["id"], index=state.media_index)
            images.setdefault("formal", images[token])
    return shot, images, words


def _inputs(stage, project_id, images, overrides):
    keys = ["image", "last_frame_image"] if stage.model == "wan" else ["image", "image2", "image3"]
    if any(int(index) >= len(stage.refs) for index in overrides):
        raise ValueError("模型已切换，请重新分配参考图")
    result = {}
    for i, source in enumerate(stage.refs):
        if str(i) in overrides and overrides[str(i)] not in images:
            raise ValueError("替换图已失效，请重新选择")
        key = overrides.get(str(i), source)
        if key == "none":
            continue
        if key == "optional_last":
            if "last" not in images:
                continue
            key = "last"
        slot = SHOT_WORKFLOW_MODELS[stage.model]["slots"][i]
        if key not in images:
            raise ValueError(f"{slot}缺少{SHOT_WORKFLOW_SOURCES.get(key, '所选图片')}，请先补图或替换来源")
        if i and keys[i - 1] not in result:
            raise ValueError("请连续选择参考图")
        path = images[key]["path"]
        try:
            resolved = _resolve_input_image(path, {"project_id": project_id, "id": 0})
        except (OSError, ValueError, RuntimeError, RunnerUnavailable) as exc:
            raise ValueError(f"{slot}文件已失效或不属于本项目，请重新选择") from exc
        if resolved.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".avif"}:
            raise ValueError(f"{slot}文件格式不支持")
        result[keys[i]] = path
    if SHOT_WORKFLOW_MODELS[stage.model]["capability"] == "video" and "image" not in result:
        raise ValueError("视频需要首帧")
    return result


def _prompts(body, shot, words, audio):
    stage = body.stage
    _, style, avoid, _, _ = SHOT_WORKFLOW_STYLES[body.style]
    neg = shot["negative_prompt"] if stage.inherit_negative else ""
    text = shot["prompt"] or shot["summary"]
    lines = [c["text"] for c in audio if c["kind"] == "dialogue" and c["text"]]
    dialogue = has_dialogue(text, lines)
    if stage.model == "ltx" and dialogue:
        text += "".join(f"\n对白「{line}」" for line in lines if line not in text)
    parts = {key: "，".join(values) for key, values in words.items()}
    parts.update(shot=text, style=style, camera="，".join(filter(None, (shot["shot_size"], shot["camera_move"]))))
    positive = []
    for block in stage.blocks:
        if block.kind == "style":
            neg = motion_library.combine_negative(neg, avoid)
        if block.kind == "motion":
            code = block.value
            if code == "auto":
                code = recommend(shot, audio, [{"kind": "character"} for _ in words["character"]])["direction"]["default"]
            if not code:
                continue
            camera = motion_library.camera(text.lower(), shot["camera_move"])
            cue = motion_library.compose(code, stage.model == "ltx", camera, neg, dialogue=dialogue)
            positive.append(cue["positive"])
            neg = cue["negative"]
        else:
            positive.append(block.value if block.kind == "text" else parts[block.kind])
    prompt = "\n".join(filter(None, positive)).strip()
    if not prompt or len(prompt) > 8000:
        raise ValueError("组合后的提示词须为 1 到 8000 字，请调整模块")
    return prompt, motion_library.combine_negative(neg, stage.negative)


def compile_stage(project_id: int, shot_id: int, body: ShotWorkflowPreview) -> dict:
    shot, images, words = bindings(project_id, shot_id)
    if body.revision != shot["revision"]:
        raise ValueError("镜头已更新，请刷新后重新预览")
    stage = body.stage
    spec = SHOT_WORKFLOW_MODELS[stage.model]
    audio = [c for c in clips.list(project_id, episode_id=shot["episode_id"], shot_id=shot_id)
             if c["mix_enabled"]]
    prompt, negative = _prompts(body, shot, words, audio)
    params = {key: getattr(stage, key) for key in spec["defaults"]}
    if any(ref.startswith("flute_") for ref in [*stage.refs, *body.overrides.values()]):
        from .flute import resolve
        board = resolve(project_id, shot, body.style, images)
        if body.board_version != board["version"]:
            raise ValueError("取笛状态图版本已变，请刷新后重新核对")
        images.update(board["images"])
    params.update(seed=stage.seed, **_inputs(stage, project_id, images, body.overrides))
    if spec["negative"]:
        params["negative_prompt"] = negative
    if stage.model == "ltx":
        graph = deepcopy(ltx_template())
        graph["6"]["inputs"].update(width=stage.width // 2, height=stage.height // 2)
        params.update(output_node="42", workflow_json=json.dumps(graph, ensure_ascii=False))
    elif stage.model == "wan":
        params.update(output_node="18")
    else:
        params.update(checkpoint=spec["checkpoint"])
    capability = spec["capability"]
    model = "comfyui-video" if capability == "video" else "comfyui-workflow"
    errors = adapters.validate_params(adapters.find(capability, "local", "comfyui"), model, params)
    if errors:
        raise ValueError(" · ".join(errors))
    route = dict(capability=capability, execution_mode="local", provider_code="comfyui", model_code=model)
    return dict(prompt=prompt, params=params, route=route)
