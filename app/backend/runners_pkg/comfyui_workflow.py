"""ComfyUI 工作流选择、模板注入及通用节点。"""
from __future__ import annotations

import json
import random
import re

from comfy_contract import SLOTS, TOKENS

from .protocol import RunnerUnavailable
from .comfyui_models import (
    _DEFAULT_COMFYUI_NEGATIVE,
    _attach_comfyui_lora,
    _flux_klein_workflow,
    _krea2_turbo_workflow,
    _qwen_image_21_workflow,
    _z_image_workflow,
)


def _comfyui_workflow_payload(
    prompt_text: str,
    params: dict,
    *,
    init_filename: str | None = None,
    video: bool = False,
) -> dict:
    """组装或参数化注入 ComfyUI API Workflow JSON 节点图。"""
    raw_wf = str(params.get("workflow_json") or "").strip()
    width = int(params.get("width", 1024) or 1024)
    height = int(params.get("height", 1024) or 1024)
    steps = int(params.get("steps", 25) or 25)
    cfg = float(7.0 if params.get("cfg") is None else params["cfg"])
    seed = int(params["seed"]) if params.get("seed") is not None else random.randint(1, 2_147_483_647)
    denoise = float(0.75 if params.get("denoise") is None else params["denoise"])
    negative = str(params.get("negative_prompt") or "").strip() or _DEFAULT_COMFYUI_NEGATIVE
    checkpoint = str(params.get("checkpoint") or "").strip()
    image_val = init_filename or "__UPLOADED_IMAGE__"

    if video:
        from .wan_video import wan_workflow

        width, height = params.get("width", 1280), params.get("height", 704)
        steps, cfg = params.get("steps", 20), params.get("cfg", 3.5)
        negative = (params.get("negative_prompt") or "").strip()
        if not raw_wf:
            return wan_workflow(prompt_text, params, seed)
    if raw_wf:
        try:
            wf = json.loads(raw_wf)
        except ValueError as exc:
            raise RunnerUnavailable(f"ComfyUI workflow_json 不是合法的 JSON：{exc}") from exc
        if not isinstance(wf, dict) or not wf:
            raise RunnerUnavailable("ComfyUI workflow_json 必须是非空节点映射对象")

        exact_map: dict[str, object] = {
            "{{prompt}}": prompt_text,
            "{{negative_prompt}}": negative,
            "{{width}}": width,
            "{{height}}": height,
            "{{steps}}": steps,
            "{{cfg}}": cfg,
            "{{seed}}": seed,
            "{{denoise}}": denoise,
            "{{checkpoint}}": checkpoint,
            "{{frames}}": params.get("frames", 49),
            "{{fps}}": params.get("fps", 16),
            **{token: image_val if key == "image" else SLOTS[key] for token, key in TOKENS.items()},
        }
        str_map: dict[str, str] = {k: str(v) for k, v in exact_map.items()}

        def _subst(val):
            if isinstance(val, str):
                if val in exact_map:
                    return exact_map[val]
                out_s = val
                for token, rep in str_map.items():
                    if token in out_s:
                        out_s = out_s.replace(token, rep)
                return out_s
            if isinstance(val, list):
                return [_subst(x) for x in val]
            if isinstance(val, dict):
                return {k: _subst(v) for k, v in val.items()}
            return val

        injected = _subst(wf)
        loaders = [n for n in injected.values() if isinstance(n, dict) and n.get("class_type") == "LoadImage"]
        for node in injected.values():
            if not isinstance(node, dict):
                continue
            ctype = str(node.get("class_type") or "")
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            if checkpoint and ctype == "CheckpointLoaderSimple" and "ckpt_name" in inputs:
                inputs["ckpt_name"] = checkpoint
            if (init_filename and ctype == "LoadImage" and len(loaders) == 1
                    and inputs.get("image") not in tuple(SLOTS.values())):
                inputs["image"] = init_filename
        return injected

    ckpt_name = checkpoint or "__AUTO_CHECKPOINT__"
    if re.search(r"krea[-_]?2[-_]turbo", ckpt_name, re.I):
        if init_filename:
            raise RunnerUnavailable("Krea 2 Turbo 内置工作流仅支持文生图，带参考图请另选编辑模型或自定义工作流")
        return _krea2_turbo_workflow(ckpt_name, prompt_text, params, width=width, height=height, seed=seed)
    is_flux3 = bool(re.search(r"flux[-_.]?3[-_.]?(?:image[-_.]?)?klein", ckpt_name, re.I))
    if is_flux3 or re.search(r"flux[-_.]?2[-_.]?klein", ckpt_name, re.I):
        return _flux_klein_workflow(
            ckpt_name,
            prompt_text,
            negative,
            params,
            is_flux3=is_flux3,
            width=width,
            height=height,
            seed=seed,
            image_val=image_val,
            has_init_image=bool(init_filename),
        )
    if re.search(r"z[-_]?image", ckpt_name, re.I):
        return _z_image_workflow(
            ckpt_name,
            prompt_text,
            params,
            width=width,
            height=height,
            seed=seed,
            image_val=image_val,
            has_init_image=bool(init_filename),
        )
    if re.search(r"qwen[-_]?image[-_.]?2[._]?1", ckpt_name, re.I):
        return _qwen_image_21_workflow(
            ckpt_name,
            prompt_text,
            negative,
            params,
            width=width,
            height=height,
            seed=seed,
            image_val=image_val,
            has_init_image=bool(init_filename),
        )
    if re.search(r"qwen[-_]?image", ckpt_name, re.I):
        if init_filename:
            raise RunnerUnavailable("Qwen Image 带参考图时需要指定支持图生图的工作流")
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image", "device": "default"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
            "6": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.1}},
            "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["7", 0], "seed": seed, "steps": int(params.get("steps", 30)), "cfg": float(params.get("cfg", 4.0)), "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": f"job_{seed}"}},
        }
    if "kontext" in ckpt_name.lower():
        flux_steps = int(params.get("steps", 20) or 20)
        wf_kontext: dict[str, dict] = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "fp8_e4m3fn"}},
            "2": {"class_type": "DualCLIPLoader", "inputs": {
                "clip_name1": "t5xxl_fp8_e4m3fn_scaled.safetensors",
                "clip_name2": "clip_l.safetensors",
                "type": "flux",
            }},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["2", 0]}},
            "6": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["4", 0], "guidance": 2.5}},
            "10": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
            "13": {"class_type": "SaveImage", "inputs": {"images": ["12", 0], "filename_prefix": f"job_{seed}"}},
        }
        positive_ref = ["6", 0]
        if init_filename:
            wf_kontext["7"] = {"class_type": "LoadImage", "inputs": {"image": image_val}}
            wf_kontext["8"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["7", 0], "vae": ["3", 0]}}
            wf_kontext["9"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["6", 0], "latent": ["8", 0]}}
            positive_ref = ["9", 0]
        model_ref = _attach_comfyui_lora(wf_kontext, params, ["1", 0], node_id="14")
        wf_kontext["11"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": positive_ref,
                "negative": ["5", 0],
                "latent_image": ["10", 0],
                "seed": seed,
                "steps": flux_steps,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        }
        return wf_kontext
    workflow: dict[str, dict] = {}
    model_ref = _attach_comfyui_lora(workflow, params, ["1", 0])
    if init_filename:
        return {
            **workflow,
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
            "4": {"class_type": "LoadImage", "inputs": {"image": init_filename}},
            "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
            "6": {
                "class_type": "KSampler",
                "inputs": {
                    "model": model_ref,
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "latent_image": ["5", 0],
                    "seed": seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": "euler_ancestral",
                    "scheduler": "normal",
                    "denoise": denoise,
                },
            },
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
            "8": {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": f"job_{seed}"}},
        }
    return {
        **workflow,
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler_ancestral",
                "scheduler": "normal",
                "denoise": 1.0,
            },
        },
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": f"job_{seed}"}},
    }
