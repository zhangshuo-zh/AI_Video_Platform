"""Wan 2.2 I2V FP8 双专家。两个采样阶段共享随机种子和同一个噪声日程。"""


def wan_workflow(prompt: str, p: dict, seed: int) -> dict:
    wf = {}

    def node(key, name, **inputs):
        wf[str(key)] = {"class_type": name, "inputs": inputs}
        return [str(key), 0]

    vae = node(30, "VAELoader", vae_name="wan_2.1_vae.safetensors")
    clip = node(2, "CLIPLoader", clip_name="umt5_xxl_fp8_e4m3fn_scaled.safetensors", type="wan")
    pos = node(3, "CLIPTextEncode", text=prompt, clip=clip)
    neg = node(4, "CLIPTextEncode", text=p.get("negative_prompt") or "", clip=clip)
    refs = {"start_image": node(6, "LoadImage", image="__UPLOADED_IMAGE__")}
    if (p.get("last_frame_image") or "").strip():
        refs["end_image"] = node(7, "LoadImage", image="__UPLOADED_LAST_FRAME_IMAGE__")
    node(5, "WanFirstLastFrameToVideo", positive=pos, negative=neg, vae=vae,
         width=p.get("width", 1280), height=p.get("height", 704), length=p.get("frames", 49),
         batch_size=1, **refs)
    steps = p.get("steps", 20)
    samples = ["5", 2]
    for i, band in enumerate(("high", "low")):
        unet = node(20 + i, "UNETLoader", unet_name=f"wan2.2_i2v_{band}_noise_14B_fp8_scaled.safetensors",
                    weight_dtype="default")
        model = node(24 + i, "ModelSamplingSD3", model=unet, shift=5.0)
        samples = node(11 + i, "KSamplerAdvanced", model=model, positive=["5", 0], negative=["5", 1],
                       latent_image=samples, add_noise="disable" if i else "enable", noise_seed=seed,
                       steps=steps, cfg=p.get("cfg", 3.5), sampler_name="euler", scheduler="simple",
                       start_at_step=steps // 2 if i else 0, end_at_step=steps if i else steps // 2,
                       return_with_leftover_noise="disable" if i else "enable")
    frames = node(17, "VAEDecodeTiled", samples=samples, vae=vae, tile_size=512, overlap=64,
                  temporal_size=64, temporal_overlap=8)
    video = node(19, "CreateVideo", images=frames, fps=p.get("fps", 16))
    node(18, "SaveVideo", video=video, filename_prefix="video/platform_wan", format="mp4", **{"format.codec": "h264"})
    return wf
