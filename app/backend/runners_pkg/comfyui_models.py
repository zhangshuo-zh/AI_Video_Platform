"""ComfyUI 模型专用节点与提示词。"""
from __future__ import annotations

import re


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
        for i in (2, 3):
            if (params.get(f"image{i}") or "").strip():
                key = str(60 + i)
                wf[key] = {"class_type": "LoadImage", "inputs": {"image": f"__UPLOADED_IMAGE{i}__"}}
                encode_inputs[f"images.image_{i}"] = [key, 0]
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
        pixels = ["6", 0]
        if not is_flux3:
            # Bound reference tokens independently of the requested output aspect ratio.
            wf["20"] = {
                "class_type": "ImageScaleToTotalPixels",
                "inputs": {"image": pixels, "upscale_method": "nearest-exact", "megapixels": 1.0, "resolution_steps": 16},
            }
            pixels = ["20", 0]
        wf["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": pixels, "vae": ["3", 0]}}
        wf["8"] = {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["4", 0], "latent": ["7", 0]}}
        positive_ref = ["8", 0]
        if is_base or not is_flux3:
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
    turbo = "turbo" in ckpt_name.lower().replace("\\", "/").split("/")[-1]
    z_steps = int(params.get("steps") or (9 if turbo else 40))
    z_cfg = float((1.0 if turbo else 4.0) if params.get("cfg") is None else params["cfg"])
    negative = "" if turbo else str(params.get("negative_prompt") or "").strip()
    z_shift = float(params.get("shift", 3.0) or 3.0)
    z_denoise = float(0.72 if params.get("denoise") is None else params["denoise"]) if has_init_image else 1.0
    wf: dict[str, dict] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["2", 0]}},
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
            "sampler_name": "euler" if turbo else "res_multistep",
            "scheduler": "simple",
            "denoise": z_denoise,
        },
    }
    wf["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}}
    wf["11"] = {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": f"job_{seed}"}}
    return wf


def _krea2_turbo_workflow(ckpt_name: str, prompt_text: str, params: dict, *, width: int, height: int, seed: int) -> dict:
    """ComfyUI Krea 2 Turbo 文生图，直接编码原始提示词。"""
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": ckpt_name, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_4b_fp8_scaled.safetensors", "type": "krea2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt_text, "clip": ["2", 0]}},
        "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": f"job_{seed}"}},
    }
    model = _attach_comfyui_lora(wf, params, ["1", 0], node_id="14")
    wf["7"] = {"class_type": "KSampler", "inputs": {
        "model": model, "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
        "seed": seed, "steps": int(params.get("steps") or 8),
        "cfg": float(1.0 if params.get("cfg") is None else params["cfg"]),
        "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
    }}
    return wf
