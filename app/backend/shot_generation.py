"""分镜的可解释推荐与实际工作流记录。推荐只预填，提交仍走原有作业权限与校验。"""
from __future__ import annotations

import json
import math
import re

import motion_library as motions


def has_dialogue(text, lines=()):
    silent = re.search(r"(?:无|没有|禁止|不含|不要)(?:对白|对话|台词|说话)|不说话|no (?:dialogue|speech)", text)
    return bool(not silent and (lines or re.search(
        r"对白|对话|台词|开口|口型|质问|低语|说道|喊道|回答|说[：:“]|反问|\b(?:says?|speaks?|dialogue|whispers?)\b", text)))


def _direct(text, s, codes, ltx, kind, dialogue, notes):
    camera = motions.camera(text, s.get("camera_move"))
    library = list(motions.options(ltx, camera, s.get("negative_prompt"), dialogue))
    primary = next((c for c in codes if c in ("take", "dial", "hold", "draw")), None) if kind == "contact" else None
    if kind == "dialogue":
        primary = "speech"
    elif kind == "action":
        primary = "fight" if "fight" in codes else None
    elif not primary:
        primary = next(iter(codes), None)
    assets = {option["code"]: option for option in library}
    selected = assets.get(primary)
    if selected and codes == ["stop", "look"]:
        selected["positive"] += " Only after settling, the eyes move first and the head follows gently."
    if "stop" in codes:
        notes.append("选同机位、双脚站稳的尾帧，单独回看承重和衣摆。")
    if camera == "fixed":
        notes.append("固定机位请用背景标志物检查平移，避免为了居中而跟拍。")
    complex_move = len(codes) >= 3 or (len(codes) >= 2 and codes != ["stop", "look"])
    if complex_move:
        notes.append("建议拆镜，按动作逐段验收。预填只补主动作，原始描述仍需按镜拆分。")
    if ltx and (selected or s.get("negative_prompt")):
        notes.append("内置 LTX 音画模板不读取负面提示词，请用正向描述约束表演。")
    direction = {"camera": camera, "codes": codes, "default": primary, "split": complex_move,
                 "library": library, "negative_active": not ltx,
                 "steps": [dict(code=c, title=motions.BY_CODE[c].title, framing=motions.BY_CODE[c].framing)
                           for c in codes]}
    # 单独的对白动作也由新版编排处理，兼容旧页面对 motion 的判断。
    return direction, selected if primary != "speech" else None


def recommend(shot, clips=(), refs=(), *, alternate=False) -> dict:
    """先保留硬性构图约束，再区分多主体动作、物件接触、原生对白和一般镜头。"""
    s = dict(shot)
    text = " ".join(str(s.get(k) or "") for k in ("summary", "prompt", "shot_size", "camera_move")).lower()
    first, last = (str(s.get(k) or "").strip() for k in ("first_frame_image", "last_frame_image"))
    lines = [str(c["text"] or "").strip() for c in clips if c["kind"] == "dialogue" and c["text"]]
    dialogue = has_dialogue(text, lines)
    action = re.search(r"交锋|交手|对打|过招|打斗|交战|格挡|招架|互搏|双剑交|对决|追逐|\b(?:duel|clash|fight)\b", text)
    pair = sum(r["kind"] == "character" for r in refs) >= 2 or re.search(r"双人|二人|两人|双方|对手|双剑|duel", text)
    codes = motions.detect(text, action=bool(action), pair=bool(pair), dialogue=dialogue)
    handling = any(code in codes for code in ("hold", "take", "dial", "draw"))
    aspect = str(s.get("aspect") or "").strip().replace("：", ":")
    layouts = {"9:16": (432, 768), "3:4": (480, 640), "2:3": (480, 720), "竖屏": (432, 768),
               "1:1": (640, 640), "4:3": (704, 528), "3:2": (768, 512), "21:9": (896, 384)}
    notes = []
    if action:
        kind, reason = "action", "多人或兵器交互需要控制位置和动作终点" if pair else "快速动作优先约束起势与收势"
        if pair:
            notes.append("先用 Qwen-Image 2.1 绑定两人和兵器，审核同框首图。若需精确招式，另配动作控制工作流。")
        if not last:
            notes.append("建议补一张收势尾帧，当前可先用首帧试拍。")
    elif handling and not (dialogue and not last and aspect not in layouts and set(codes) <= {"hold", "speech", "look"}):
        kind, reason = "contact", ("道具近景优先锁定盘面和变化后的状态" if "dial" in codes else
                                  "手部接触道具，优先控制握持、遮挡和道具方位")
        if "draw" in codes:
            reason = "出鞘镜头优先控制剑身、鞘口和持剑手的相对位置"
        if not last:
            notes.append("补上抓握或托起后的尾帧能更明确地控制动作终点。")
    elif last:
        kind, reason = "anchors", "分镜已有尾帧，优先保留首尾构图"
    elif aspect in layouts:
        kind, reason = "aspect", "指定画幅适合可调整尺寸的 Wan 工作流"
    elif dialogue:
        kind, reason = "dialogue", "分镜含对白或口型表演，适合单首帧同步生成音画"
    elif "stop" in codes or "walk" in codes:
        kind, reason = "gait", "单首帧短步表演，先试自然重心。要求准确落点时加尾帧，改用 Wan 首尾帧"
    elif "react" in codes or "look" in codes:
        kind, reason = "reaction", "眼神和转头变化细微，优先单首帧近景与连贯表情"
    else:
        kind, reason = "scene", "环境和常规运镜适合单首帧生成，可保留环境音"
    ltx = kind in {"dialogue", "scene", "gait", "reaction"}
    # 精确尾帧和指定画幅是硬约束。可换路线时提供独立计算的参数，禁止把 Wan 参数带入音画模板。
    switchable = not last and aspect not in layouts
    if switchable and alternate:
        ltx = not ltx
        reason = ("单帧音画对照，适合看自然表演，需另查接触位置与收势" if ltx else
                  "单帧无声对照，可使用负面词约束步态、机位和道具")
    if not switchable:
        notes.append("保留指定尾帧或画幅，此处不切换到单首帧音画模板。")
    if last and kind in {"contact", "action"}:
        reason += "，沿用首尾帧"
    if not ltx and dialogue:
        notes.append("本路线不生成原声，建议对白另切近景或后配。")
    if ltx and lines:
        notes.append("若已配独立对白，合成时请核对原声模式，避免重复人声。")
    if not first:
        notes.append("请先在镜头设定中指定首帧。")
    fps, step = (24, 8) if ltx else (16, 4)
    duration = float(s.get("duration") or 3)
    frames = max(1, math.ceil((duration * fps - 1) / step)) * step + 1
    if frames > 513:
        notes.append("时长超过单镜上限，请先拆镜。")
    width, height = (1536, 896) if ltx else layouts.get(aspect, (832, 480))
    params = {"width": width, "height": height, "frames": frames, "fps": fps, "image": first,
              "output_node": "42" if ltx else "18"}
    if not ltx:
        params.update(steps=20, cfg=3.5, last_frame_image=last, negative_prompt=s.get("negative_prompt") or "")
    prompt = str(s.get("prompt") or s.get("summary") or "").strip()
    if not prompt:
        notes.append("请填写镜头描述或提示词。")
    if ltx and dialogue:
        prompt += "".join(f"\n对白「{line}」" for line in lines if line and line not in prompt)
    direction, motion = _direct(text, s, codes, ltx, kind, dialogue, notes)
    return {"direction": direction, "switchable": switchable, "kind": kind, "motion": motion, "reason": reason, "notes": notes, "workflow": "ltx-av" if ltx else "wan-i2v",
            "title": "LTX-2.5 · 单帧音画" if ltx else "Wan 2.2 · " + ("首尾帧" if last else "首帧"),
            "params": params, "prompt": prompt, "ready": bool(first and frames <= 513 and prompt)}


def for_workbench(shot, clips, refs) -> dict:
    from services.errors import JobInvalid
    from services.jobs_pkg.admission import resolve_job_route

    plan = recommend(shot, clips, refs)
    if plan["switchable"]:
        plan["alternate"] = recommend(shot, clips, refs, alternate=True)
    try:
        resolve_job_route("video", "local", "comfyui", "comfyui-video")
    except JobInvalid:
        plan["ready"] = False
        if plan.get("alternate"):
            plan["alternate"]["ready"] = False
            plan["alternate"]["notes"].append("请先在模型中心启用 ComfyUI 视频路线及实例。")
        plan["notes"].append("请在模型中心启用 ComfyUI 视频路线及实例。")
    plan["route"] = {"capability": "video", "execution_mode": "local",
                     "provider_code": "comfyui", "model_code": "comfyui-video"}
    return plan


def meter_snapshot(job: dict, workflow: dict) -> dict:
    """随请求和资源记录冻结实际使用的权重及当时时价。"""
    from repositories.engine_instances import engine_instances

    instance = engine_instances.instance(job["engine_instance_id"]) if job.get("engine_instance_id") else None
    weights = [str(n.get("inputs", {}).get("unet_name") or "") for n in workflow.values()
               if n.get("class_type") == "UNETLoader"]
    classes = {n["class_type"] for n in workflow.values()}
    if any("wan2.2" in w.lower() for w in weights) and "WanFirstLastFrameToVideo" in classes:
        dual = any(n.get("inputs", {}).get("end_image") for n in workflow.values()
                   if n["class_type"] == "WanFirstLastFrameToVideo")
        title = "Wan 2.2 · " + ("首尾帧" if dual else "首帧")
    elif any("ltx-2.5" in w.lower() for w in weights) and "LTXVAudioVAEDecode" in classes:
        title = "LTX-2.5 · 音画"
    else:
        title = "ComfyUI · 自定义"
    return {"workflow": title, "hourly_micros": instance["hourly_price_micros"] if instance else None,
            "currency": instance["currency"] if instance else None,
            "gpu_name": instance["gpu_name"] if instance else None}


def unpack(raw) -> dict:
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, RecursionError):
        return {}
    return obj if isinstance(obj, dict) else {}


def measurements(raw) -> dict:
    data = unpack(raw)
    snapshot = unpack(data.get("generation"))
    values = unpack(unpack(data.get("provider")).get("comfy_metrics"))
    def number(obj, key):
        n = obj.get(key)
        return n if type(n) is int and 0 <= n < 2**60 else None

    device = unpack(values.get("gpu"))
    gpu = None
    if number(device, "samples") and number(device, "total_bytes") and number(device, "peak_bytes") is not None:
        if device["peak_bytes"] <= device["total_bytes"]:
            gpu = dict(samples=device["samples"], total_bytes=device["total_bytes"], peak_bytes=device["peak_bytes"],
                       device=str(device.get("device") or "")[:100])
    return dict(frozen=bool(snapshot), workflow=str(snapshot.get("workflow") or "")[:100],
                hourly_micros=number(snapshot, "hourly_micros"), currency=str(snapshot.get("currency") or "")[:12],
                gpu_name=str(snapshot.get("gpu_name") or "")[:100], gpu=gpu, execution_ms=number(values, "execution_ms"),
                transfer_ms=number(values, "transfer_ms"))
