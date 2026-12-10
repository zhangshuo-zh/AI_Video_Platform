"""执行器 image 域。"""
from __future__ import annotations

import json
import random
import re
import sqlite3
import sys
from pathlib import Path

import jobfiles
import runtime

from .cloud import _secret_envs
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



_DEFAULT_COMFYUI_NEGATIVE = (
    "lowres, bad anatomy, bad hands, text, error, missing fingers, extra digit, "
    "fewer digits, cropped, worst quality, low quality, normal quality, "
    "jpeg artifacts, signature, watermark, username, blurry, multiple views, "
    "collage, grid, comic"
)


def _attach_comfyui_lora(
    workflow: dict[str, dict],
    params: dict,
    model_ref: list,
    *,
    node_id: str = "14",
) -> list:
    """按参数挂载可选 LoraLoaderModelOnly，未传 lora 时原样透传模型引用。"""
    lora_name = str(params.get("lora") or "").strip()
    if not lora_name:
        return model_ref
    lora_strength = float(0.75 if params.get("lora_strength") is None else params["lora_strength"])
    workflow[node_id] = {
        "class_type": "LoraLoaderModelOnly",
        "inputs": {
            "model": model_ref,
            "lora_name": lora_name,
            "strength_model": lora_strength,
        },
    }
    return [node_id, 0]


def _qwen_image_21_workflow(
    ckpt_name: str,
    prompt_text: str,
    negative: str,
    params: dict,
    *,
    width: int,
    height: int,
    seed: int,
    image_val: str,
    has_init_image: bool,
) -> dict:
    """组装 ComfyUI 官方 Qwen-Image-2.1 / 2.1-Turbo 文生图或参考图编辑工作流。"""
    wf: dict[str, dict] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "qwen3vl_8b_int8_convrot.safetensors",
                "type": "qwen_image",
                "device": "default",
            },
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_2.1_vae_bf16.safetensors"}},
    }
    model_ref = _attach_comfyui_lora(wf, params, ["1", 0], node_id="14")
    wf["4"] = {
        "class_type": "QwenImage21Cache",
        "inputs": {"model": model_ref, "device": "auto", "dtype": "default"},
    }
    edit_resolution = max(32, min(4096, round(max(width, height, 1024) / 32) * 32))
    encode_inputs: dict[str, object] = {
        "clip": ["2", 0],
        "prompt": prompt_text,
        "negative_prompt": negative,
        "resolution": edit_resolution,
    }
    explicit_canvas = bool(params.get("width") and params.get("height"))
    if has_init_image:
        wf["6"] = {"class_type": "LoadImage", "inputs": {"image": image_val}}
        encode_inputs["vae"] = ["3", 0]
        encode_inputs["images.image_1"] = ["6", 0]
        if explicit_canvas:
            wf["7"] = {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
            latent_ref = ["7", 0]
        else:
            latent_ref = ["5", 2]
    else:
        wf["7"] = {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
        latent_ref = ["7", 0]
    wf["5"] = {"class_type": "TextEncodeQwenImage21", "inputs": encode_inputs}

    cfg_val = float(1.0 if params.get("cfg") is None else params["cfg"])
    is_turbo = "turbo" in ckpt_name.lower()
    raw_steps = params.get("steps")
    if is_turbo and (raw_steps is None or int(raw_steps) == 8):
        wf["8"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}}
        wf["9"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}}
        wf["10"] = {
            "class_type": "ManualSigmas",
            "inputs": {"sigmas": "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"},
        }
        wf["11"] = {
            "class_type": "CFGGuider",
            "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["5", 1], "cfg": cfg_val},
        }
        wf["12"] = {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {
                "noise": ["8", 0],
                "guider": ["11", 0],
                "sampler": ["9", 0],
                "sigmas": ["10", 0],
                "latent_image": latent_ref,
            },
        }
        samples_ref = ["12", 0]
    else:
        qwen21_steps = int((8 if is_turbo else 25) if raw_steps is None else raw_steps)
        wf["8"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": ["4", 0],
                "positive": ["5", 0],
                "negative": ["5", 1],
                "latent_image": latent_ref,
                "seed": seed,
                "steps": qwen21_steps,
                "cfg": cfg_val,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        }
        samples_ref = ["8", 0]

    wf["13"] = {"class_type": "VAEDecode", "inputs": {"samples": samples_ref, "vae": ["3", 0]}}
    wf["15"] = {"class_type": "SaveImage", "inputs": {"images": ["13", 0], "filename_prefix": f"job_{seed}"}}
    return wf


_NON_CHAR_FLUX3_RE = re.compile(
    r"\b(?:environment render|environment concept art|background art|uninhabited|"
    r"establishing shot|aerial shot|architectural|still-life|still life|"
    r"prop render|prop concept art|prop design sheet|prop turnaround|closed prop|"
    r"surface engravings|reference scene|reference prop)\b",
    re.I,
)


def _polish_flux3_prompt(prompt_text: str, art_style: str, asset_kind: str = "") -> str:
    """为 FLUX.3 Klein（Qwen3-VL-4B 且蒸馏版无负向词）清理 Danbooru 标签并注入东方国漫美学引导。"""
    if not prompt_text:
        return prompt_text
    noisy_tags = ("1boy", "1girl", "male focus", "female focus", "masculine jawline", "masterpiece", "solo")
    parts = [p.strip() for p in prompt_text.replace("，", ",").split(",")]
    cleaned = [p for p in parts if p and p.lower() not in noisy_tags]
    body = ", ".join(cleaned) if cleaned else prompt_text
    is_non_character = asset_kind in ("scene", "prop") or bool(_NON_CHAR_FLUX3_RE.search(body))
    if is_non_character:
        if art_style in ("25d", "3d"):
            prefix = (
                "Chinese 3D donghua CG aesthetic (like A Record of a Mortal's Journey to Immortality), "
                "refined Oriental architectural and material craftsmanship, realistic textures and volumetric lighting. "
            )
        else:
            prefix = "Refined 2D anime illustration style, clean crisp lineart and luminous cel-shading. "
        if "Chinese 3D donghua CG aesthetic" in body or "Refined 2D anime illustration style" in body:
            return body
        return prefix + body
    if art_style in ("25d", "3d"):
        prefix = (
            "Chinese 3D donghua CG aesthetic (like A Record of a Mortal's Journey to Immortality), "
            "refined East Asian Chinese facial features with soft gentle jawline, smooth fair porcelain skin, "
            "delicate phoenix eyes and fine brows (NOT Western, NOT Caucasian, avoid deep-set eye sockets or square Western jaw). "
        )
    else:
        prefix = (
            "Refined East Asian 2D anime illustration style, delicate Chinese/Japanese anime facial features, "
            "clean crisp lineart and luminous cel-shading (NOT Western, NOT Caucasian, NOT 3D photorealistic). "
        )
    if "NOT Western" in body:
        return body
    return prefix + body


def _flux_klein_workflow(
    ckpt_name: str,
    prompt_text: str,
    negative: str,
    params: dict,
    *,
    is_flux3: bool,
    width: int,
    height: int,
    seed: int,
    image_val: str,
    has_init_image: bool,
) -> dict:
    """组装 ComfyUI FLUX.2 / FLUX.3 [Klein]（蒸馏 / Base）文生图或参考图编辑工作流。"""
    is_base = "base" in ckpt_name.lower()
    if is_flux3:
        clip_name = "qwen3vl_4b_int8_convrot.safetensors"
        default_steps = 50 if is_base else 16
        default_cfg = 3.5 if is_base else 1.0
        prompt_text = _polish_flux3_prompt(
            prompt_text,
            str(params.get("_art_style") or "2d"),
            str(params.get("_asset_kind") or ""),
        )
    else:
        clip_name = "qwen_3_4b.safetensors"
        default_steps = 20 if is_base else 4
        default_cfg = 5.0 if is_base else 1.0

    klein_steps = int(default_steps if params.get("steps") is None else params["steps"])
    klein_cfg = float(default_cfg if params.get("cfg") is None else params["cfg"])

    wf: dict[str, dict] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": clip_name, "type": "flux3" if is_flux3 else "flux2", "device": "default"},
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
    }
    model_ref = _attach_comfyui_lora(wf, params, ["1", 0], node_id="14")

    if is_base:
        wf["5"] = {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}}
    else:
        wf["5"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}}

    positive_ref: list = ["4", 0]
    negative_ref: list = ["5", 0]
    if has_init_image:
        wf["6"] = {"class_type": "LoadImage", "inputs": {"image": image_val}}
        wf["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["6", 0], "vae": ["3", 0]}}
        wf["8"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["4", 0], "latent": ["7", 0]}}
        positive_ref = ["8", 0]
        if is_base:
            wf["17"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["5", 0], "latent": ["7", 0]}}
            negative_ref = ["17", 0]

    wf["9"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
    if is_flux3:
        wf["19"] = {
            "class_type": "ModelSamplingFlux",
            "inputs": {"model": model_ref, "max_shift": 2.77259, "base_shift": 2.77259, "width": width, "height": height},
        }
        wf["15"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": ["19", 0],
                "positive": positive_ref,
                "negative": negative_ref,
                "latent_image": ["9", 0],
                "seed": seed,
                "steps": klein_steps,
                "cfg": klein_cfg,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        }
    else:
        wf["10"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}}
        wf["11"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}}
        wf["12"] = {"class_type": "Flux2Scheduler", "inputs": {"steps": klein_steps, "width": width, "height": height}}
        wf["13"] = {
            "class_type": "CFGGuider",
            "inputs": {"model": model_ref, "positive": positive_ref, "negative": negative_ref, "cfg": klein_cfg},
        }
        wf["15"] = {
            "class_type": "SamplerCustomAdvanced",
            "inputs": {
                "noise": ["10", 0],
                "guider": ["13", 0],
                "sampler": ["11", 0],
                "sigmas": ["12", 0],
                "latent_image": ["9", 0],
            },
        }
    wf["16"] = {"class_type": "VAEDecode", "inputs": {"samples": ["15", 0], "vae": ["3", 0]}}
    wf["18"] = {"class_type": "SaveImage", "inputs": {"images": ["16", 0], "filename_prefix": f"job_{seed}"}}
    return wf


def _z_image_workflow(
    ckpt_name: str,
    prompt_text: str,
    params: dict,
    *,
    width: int,
    height: int,
    seed: int,
    image_val: str,
    has_init_image: bool,
) -> dict:
    """组装 Z-Image / Z-Image-Turbo 的 ComfyUI 节点图（UNET + Qwen3-4B lumina2 + AE VAE）。"""
    z_steps = int(params.get("steps", 9) or 9)
    z_cfg = float(1.0 if params.get("cfg") is None else params["cfg"])
    z_shift = float(params.get("shift", 3.0) or 3.0)
    z_denoise = float(0.72 if params.get("denoise") is None else params["denoise"]) if has_init_image else 1.0
    wf: dict[str, dict] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["2", 0]}},
    }
    model_ref = _attach_comfyui_lora(wf, params, ["1", 0], node_id="14")
    wf["6"] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": model_ref, "shift": z_shift}}
    if has_init_image:
        wf["7"] = {"class_type": "LoadImage", "inputs": {"image": image_val}}
        wf["8"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["7", 0], "vae": ["3", 0]}}
        latent_ref = ["8", 0]
    else:
        wf["7"] = {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
        latent_ref = ["7", 0]
    wf["9"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["6", 0],
            "positive": ["4", 0],
            "negative": ["5", 0],
            "latent_image": latent_ref,
            "seed": seed,
            "steps": z_steps,
            "cfg": z_cfg,
            "sampler_name": "euler",
            "scheduler": "simple",
            "denoise": z_denoise,
        },
    }
    wf["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}}
    wf["11"] = {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": f"job_{seed}"}}
    return wf


def _comfyui_workflow_payload(
    prompt_text: str,
    params: dict,
    *,
    init_filename: str | None = None,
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
            "{{image}}": image_val,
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
        for node in injected.values():
            if not isinstance(node, dict):
                continue
            ctype = str(node.get("class_type") or "")
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            if checkpoint and ctype == "CheckpointLoaderSimple" and "ckpt_name" in inputs:
                inputs["ckpt_name"] = checkpoint
            if init_filename and ctype == "LoadImage":
                inputs["image"] = init_filename
        return injected

    ckpt_name = checkpoint or "__AUTO_CHECKPOINT__"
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
    if init_filename:
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
            "4": {"class_type": "LoadImage", "inputs": {"image": init_filename}},
            "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
            "6": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["1", 0],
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
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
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
            if old_inst is None or not old_inst["enabled"]:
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
    out = outputs / f"{job['id']}-comfyui.png"
    receipt = outputs / f"{job['id']}-comfyui-receipt.json"
    request_path = outputs / f"{job['id']}-comfyui-request.json"

    resume = _comfyui_resume(job, endpoint, outputs=outputs)
    init_target: Path | None = None
    init_image = str(params.get("image") or "").strip()
    if init_image:
        init_target = _resolve_input_image(init_image, job, label="参考底图")
    raw_wf = str(params.get("workflow_json") or "").strip()
    prompt_text = str(job["prompt_snapshot"] or "")
    eff_params = dict(params)
    if not raw_wf:
        eff_params["_art_style"] = _project_art_style(job)
        asset_kind = _project_asset_kind(job)
        if asset_kind:
            eff_params["_asset_kind"] = asset_kind
        prompt_text, neg = _apply_project_art_style(prompt_text, str(eff_params.get("negative_prompt") or "").strip(), job)
        if neg:
            eff_params["negative_prompt"] = neg
    workflow = _comfyui_workflow_payload(
        prompt_text,
        eff_params,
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
        "poll_interval": 0.8,
        "poll_timeout": 600,
        **resume,
    }
    if secret_env:
        request["secret_env"] = secret_env
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    argv = [sys.executable, str(ENGINE_HTTP_RUNNER), str(request_path)]
    return RunSpec(
        runner="comfyui",
        argv=argv,
        cwd=outputs,
        expected=[out],
        media="image",
        meta={
            "adapter": "comfyui",
            "model": model_code,
            "endpoint": endpoint,
            "request_path": str(request_path),
            "result_path": str(receipt),
            "node_count": len(workflow),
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
        init_target = _resolve_input_image(init_image, job, label="参考底图")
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
