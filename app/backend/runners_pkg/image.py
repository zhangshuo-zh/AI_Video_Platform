"""执行器 image 域。"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from comfy_contract import SLOTS
import jobfiles
import runtime

from .cloud import _secret_envs
from .comfyui_models import (
    _DEFAULT_COMFYUI_NEGATIVE as _DEFAULT_COMFYUI_NEGATIVE,
    _attach_comfyui_lora as _attach_comfyui_lora,
    _qwen_image_21_workflow as _qwen_image_21_workflow,
    _NON_CHAR_FLUX3_RE as _NON_CHAR_FLUX3_RE,
    _polish_flux3_prompt as _polish_flux3_prompt,
    _flux_klein_workflow as _flux_klein_workflow,
    _z_image_workflow as _z_image_workflow,
    _krea2_turbo_workflow as _krea2_turbo_workflow,
)
from .comfyui_workflow import _comfyui_workflow_payload as _comfyui_workflow_payload
from .common import _need_runtime, _probe_job_engine
from .inputs import _resolve_input_image
from .protocol import ENGINE_HTTP_RUNNER, RunnerUnavailable, RunSpec


def _mflux(job, params: dict, outputs: Path) -> RunSpec:
    probe = runtime.probe_mflux()
    _need_runtime(probe)
    v = probe.values
    out = outputs / f"{job['id']}-mflux.png"
    seed = int(params.get("seed", 42))
    width = int(params.get("width", 1024))
    height = int(params.get("height", 1024))
    steps = int(params.get("steps", 4))
    # 权重用社区转好的 Q4 档，不用 `--model schnell` 拉官方仓库：
    #   1) 官方 black-forest-labs/FLUX.1-schnell 是 gated 仓库，worker 没有 HF token 就 401；
    #   2) 官方整包 33.7GB，且 `--quantize 8` 在 16GB 机器上装不下。
    # Q4 是同一套 FLUX.1-schnell 权重的 MLX 量化转换（Apache-2.0），9.6GB，
    # 量化级别已经写进权重，所以不能再传 `--quantize`（传了会和已存的量化打架）。
    # 2026-11-05 在 M4 Air 16GB 实测 512×512、4 步：墙钟 102s、MLX 峰值 9.97GB、
    # 进程峰值 footprint 12.3GB；1024×1024 未测，按 512 的余量不要在这台机器上默认跑。
    argv = [v["cli"], "--model", "mflux-community/flux-1-schnell-mflux-q4",
            "--base-model", "schnell",
            "--prompt", job["prompt_snapshot"],
            "--steps", str(steps), "--seed", str(seed),
            "--width", str(width), "--height", str(height),
            "--output", str(out)]
    return RunSpec(
        runner="mflux", argv=argv, cwd=outputs, expected=[out], media="image",
        meta={"adapter": "mflux", "model": job["model_code"],
              "cli": v["cli"], "seed": seed,
              "width": width, "height": height, "steps": steps})




# ---------- 本机常驻服务型引擎（W-B：Draw Things）----------
# 与上面几档的区别只在"怎么把活儿交出去"：这里是往一个已经在跑的本地服务
# 发一次 HTTP，产物从响应体的 base64 里落盘。请求与落盘都在子进程
# （`engine_http_run.py`）里做，worker 侧沿用 `_pump` 那套超时与取消，
# 长不出第二套执行封装。
DRAW_THINGS_PATH = "/sdapi/v1/txt2img"


def _project_asset_kind(job) -> str:
    aid = job["target_asset_id"] if job is not None and "target_asset_id" in job.keys() else None
    if aid is not None:
        try:
            from repositories.content import assets as asset_repo
            row = asset_repo.get(int(aid))
            if row is not None and "kind" in row.keys() and row["kind"]:
                return str(row["kind"])
        except (sqlite3.Error, TypeError, ValueError):
            pass
    return ""


def _project_art_style(job) -> str:
    pid = job["project_id"] if job is not None and "project_id" in job.keys() else None
    art_style = "2d"
    if pid is not None:
        try:
            from repositories.projects import projects as project_repo
            proj = project_repo.get(int(pid))
            if proj is not None and "art_style" in proj.keys() and proj["art_style"]:
                art_style = str(proj["art_style"])
        except (sqlite3.Error, TypeError, ValueError):
            pass
    return art_style


def _apply_project_art_style(prompt_text: str, negative: str, job) -> tuple[str, str]:
    """按项目 art_style（2d / 25d / 3d）剥离互斥词并补齐画风负向词。"""
    art_style = _project_art_style(job)
    if art_style in ("25d", "3d"):
        banned = ("cel-shaded", "cel shaded", "flat colors", "flat color", "clean crisp lineart", "lineart", "2d")
        parts = [p.strip() for p in prompt_text.replace("，", ",").split(",")]
        cleaned = [p for p in parts if p and not any(b in p.lower() for b in banned)]
        if cleaned:
            prompt_text = ", ".join(cleaned)
        extra_neg = "2d, lineart, cel-shaded, flat color, sketch"
        negative = f"{negative}, {extra_neg}" if negative else extra_neg
    else:
        extra_neg = "3d render, unreal engine, octane render, photorealistic"
        negative = f"{negative}, {extra_neg}" if negative else extra_neg
    return prompt_text, negative


def _comfyui_retry_record(job_id: int, suffix: str, *, max_bytes: int) -> dict:
    rel = f"{job_id}/outputs/{job_id}-comfyui-{suffix}.json"
    try:
        path = jobfiles._resolve(rel)
        if path != jobfiles.JOBS_DIR.resolve() / rel:
            raise ValueError("redirected job file")
        with path.open("rb") as source:
            data = source.read(max_bytes + 1)
        if len(data) <= max_bytes:
            value = json.loads(data)
            if isinstance(value, dict):
                return value
    except FileNotFoundError:
        return {}
    except (ValueError, OSError, RuntimeError, jobfiles.JobPathError):
        pass
    raise RunnerUnavailable("原 ComfyUI 作业记录无法读取，请先核对引擎队列")


def _comfyui_resume(job, endpoint: str, outputs: Path | None = None) -> dict:
    parent_id = job["retry_of_job_id"] if "retry_of_job_id" in job.keys() else None
    if parent_id is None:
        return {}
    confirmed_resubmit = bool(outputs and (outputs / "comfyui-confirmed-resubmit.flag").is_file())
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs

    child_id = job["id"]
    while parent_id is not None:
        original = jobs.get(parent_id)
        if (original is None or parent_id >= child_id
                or original["project_id"] != job["project_id"]
                or original["provider_code"] != job["provider_code"]):
            raise RunnerUnavailable("无法确认原 ComfyUI 作业归属，请先核对引擎队列")
        if original["engine_instance_id"] != job["engine_instance_id"]:
            old_id = original["engine_instance_id"]
            old_inst = engine_instances.instance(old_id) if old_id is not None else None
            # 原实例已删除或已停用（例如重建了新的远程隧道节点），旧队列已失效，允许在新实例重新提交。
            if original["capability"] != "video" and (old_inst is None or not old_inst["enabled"]):
                return {}
            raise RunnerUnavailable("无法确认原 ComfyUI 作业归属，请先核对引擎队列")
        receipt = _comfyui_retry_record(parent_id, "receipt", max_bytes=65536)
        error = receipt.get("error")
        if error == "comfyui_exec_error":
            # 引擎已明确结束这条任务，允许重新提交。
            return {}
        prompt_id = receipt.get("prompt_id") or original["provider_request_id"]
        if prompt_id:
            request = _comfyui_retry_record(parent_id, "request", max_bytes=2_000_000)
            if request.get("engine") != "comfyui" or request.get("endpoint") != endpoint:
                raise RunnerUnavailable("原 ComfyUI 任务的引擎端点无法匹配，请先核对原引擎")
            checkpoints = receipt.get("checkpoints")
            return {"resume_prompt_id": prompt_id,
                    **({"prior_meter": request.get("meter_snapshot"), "prior_gpu":
                        (receipt.get("comfy_metrics") or {}).get("gpu")} if original["capability"] == "video" else {}),
                    "resume_checkpoints": checkpoints if isinstance(checkpoints, list) else []}
        if (receipt.get("submission_uncertain", error in
                       ("comfyui_submit_unconfirmed", "comfyui_no_prompt_id", "comfyui_submit_failed"))
                or (not receipt and original["error_code"] in
                    ("provider_comfyui_submit_failed", "provider_comfyui_no_prompt_id"))):
            if confirmed_resubmit:
                return {}
            raise RunnerUnavailable("原 ComfyUI 提交未确认，请先在引擎队列核对")
        child_id, parent_id = parent_id, original["retry_of_job_id"]
    return {}


def _comfyui(job, params: dict, outputs: Path, model_code: str) -> RunSpec:
    """ComfyUI：把参数注入 API Workflow JSON，经由 engine_http_run 跑 /prompt→/history→/view。"""
    _, endpoint, secret_env = _probe_job_engine(job, "comfyui", "ComfyUI")
    video = model_code == "comfyui-video"
    out = outputs / f"{job['id']}-comfyui.{'mp4' if video else 'png'}"
    receipt = outputs / f"{job['id']}-comfyui-receipt.json"
    request_path = outputs / f"{job['id']}-comfyui-request.json"

    resume = _comfyui_resume(job, endpoint, outputs=outputs)
    additional = {key: str(_resolve_input_image(params[key], dict(job), label=key))
                  for key in SLOTS if key != "image" and (params.get(key) or "").strip()}
    init_target: Path | None = None
    init_image = str(params.get("image") or "").strip()
    if init_image:
        init_target = _resolve_input_image(init_image, dict(job), label="参考底图")
    if video or additional:
        import imagetypes

        for path in [init_target, *map(Path, additional.values())]:
            if path is not None:
                with path.open("rb") as stream:
                    if path.stat().st_size > imagetypes.MAX_IMAGE_BYTES or not imagetypes.sniff(stream.read(32)):
                        raise RunnerUnavailable("参考图须为不超过 20 MiB 的 PNG、JPEG 或 WebP 文件")
    raw_wf = str(params.get("workflow_json") or "").strip()
    prompt_text = str(job["prompt_snapshot"] or "")
    eff_params = dict(params)
    if not raw_wf and not video:
        eff_params["_art_style"] = _project_art_style(job)
        asset_kind = _project_asset_kind(job)
        if asset_kind:
            eff_params["_asset_kind"] = asset_kind
        prompt_text, neg = _apply_project_art_style(prompt_text, str(eff_params.get("negative_prompt") or "").strip(), job)
        if neg:
            eff_params["negative_prompt"] = neg
    workflow = _comfyui_workflow_payload(
        prompt_text,
        eff_params, video=video,
        init_filename="__UPLOADED_IMAGE__" if init_target is not None else None,
    )
    request: dict = {
        "engine": "comfyui",
        "endpoint": endpoint,
        "workflow": workflow,
        "init_image": str(init_target) if init_target is not None else "",
        "client_id": f"fastvideo-{job['id']}",
        "output": str(out),
        "receipt": str(receipt),
        "reference_images": additional,
        "media": "video" if video else "image",
        "output_node": (params.get("output_node") or "").strip(),
        "poll_interval": 3 if video else 0.8,
        "poll_timeout": params.get("poll_timeout", 5400) if video else 600,
        **resume,
    }
    if video:
        from shot_generation import meter_snapshot

        request["measure_gpu"] = True
        request["meter_snapshot"] = resume.get("prior_meter") or meter_snapshot(dict(job), workflow)
    if secret_env:
        request["secret_env"] = secret_env
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    argv = [sys.executable, str(ENGINE_HTTP_RUNNER), str(request_path)]
    return RunSpec(
        runner="comfyui",
        argv=argv,
        cwd=outputs,
        expected=[out],
        media="video" if video else "image",
        meta={
            "adapter": "comfyui",
            "model": model_code,
            "endpoint": endpoint,
            "request_path": str(request_path),
            "result_path": str(receipt),
            "node_count": len(workflow),
            **({"generation": request["meter_snapshot"]} if video else {}),
        },
        pass_env=_secret_envs(request),
    )




def _draw_things(job, params: dict, outputs: Path, model_code: str) -> RunSpec:
    status, endpoint, secret_env = _probe_job_engine(job, "draw_things", "Draw Things")
    out = outputs / f"{job['id']}-draw_things.png"
    receipt = outputs / f"{job['id']}-draw-things-receipt.json"
    request_path = outputs / f"{job['id']}-draw-things-request.json"

    body = {"prompt": job["prompt_snapshot"],
            "width": int(params.get("width", 1024)),
            "height": int(params.get("height", 1024)),
            "steps": int(params.get("steps", 16))}
    negative = str(params.get("negative_prompt") or "").strip()
    if negative:
        body["negative_prompt"] = negative
    if params.get("guidance_scale") is not None:
        body["guidance_scale"] = float(params["guidance_scale"])
    if params.get("seed") is not None:
        body["seed"] = int(params["seed"])

    req_path = DRAW_THINGS_PATH
    request: dict = {
        "endpoint": endpoint, "path": req_path, "body": body,
        "output": str(out), "receipt": str(receipt), "timeout": 600,
    }
    if secret_env:
        request["secret_env"] = secret_env
    init_image = str(params.get("init_image") or "").strip()
    if init_image:
        init_target = _resolve_input_image(init_image, dict(job), label="参考底图")
        request["path"] = "/sdapi/v1/img2img"
        request["init_image"] = str(init_target)
        strength = params.get("strength")
        body["denoising_strength"] = float(0.65 if strength is None else strength)

    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    argv = [sys.executable, str(ENGINE_HTTP_RUNNER), str(request_path)]
    return RunSpec(
        runner="draw_things", argv=argv, cwd=outputs, expected=[out], media="image",
        meta={"adapter": "draw_things", "model": model_code, "endpoint": endpoint,
              "engine_model": status.values.get("model") or "",
              "request_path": str(request_path), "result_path": str(receipt),
              "body": body},
        pass_env=_secret_envs(request))
