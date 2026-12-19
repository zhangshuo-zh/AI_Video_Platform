"""平台上传槽位与 ComfyUI 节点的显式映射。静态引擎文件名保持原样。"""
import json
import re

SLOTS = {"image": "__UPLOADED_IMAGE__", "image2": "__UPLOADED_IMAGE2__",
         "image3": "__UPLOADED_IMAGE3__", "last_frame_image": "__UPLOADED_LAST_FRAME_IMAGE__"}
TOKENS = {token: key for key, marker in SLOTS.items() for token in ("{{" + key + "}}", marker)}


def validate(params: dict, *, video: bool) -> list[str]:
    raw = (params.get("workflow_json") or "").strip()
    if len(raw.encode("utf-8")) > 256 * 1024:
        return ["工作流 JSON 不能超过 256 KB"]
    supplied = {k for k in SLOTS if (params.get(k) or "").strip()}
    if not raw:
        if video:
            if "image" not in supplied:
                return ["内置 Wan 视频需要首帧 image，其他工作流请提供 API JSON"]
            if (params.get("frames", 49) - 1) % 4 or params.get("frames", 49) < 5:
                return ["Wan 视频帧数须为 4n+1，至少 5 帧"]
            if params.get("width", 1280) % 16 or params.get("height", 704) % 16:
                return ["Wan 视频宽高需为 16 的倍数"]
            if supplied - {"image", "last_frame_image"}:
                return ["内置 Wan 只接收首帧与尾帧，其他参考图请使用自定义工作流"]
            if (params.get("output_node") or "").strip() not in ("", "18"):
                return ["内置 Wan 输出节点为 18"]
        elif supplied - {"image"}:
            if not re.search(r"qwen[-_]?image[-_.]?2[._]?1", params.get("checkpoint") or "", re.I):
                return ["多参考图需要 Qwen-Image 2.1 或显式绑定参考图的自定义工作流"]
            if "image" not in supplied or "image2" not in supplied:
                return ["请从 image、image2 到 image3 顺序填写参考图"]
        return []
    try:
        wf = json.loads(raw)
    except (ValueError, RecursionError):
        return ["请提供有效的 ComfyUI API 工作流 JSON"]
    if not isinstance(wf, dict) or not wf or not all(isinstance(n, dict) and isinstance(n.get("class_type"), str)
                                                    and isinstance(n.get("inputs", {}), dict) for n in wf.values()):
        return ["请导出 API 格式的节点图"]
    selected = (params.get("output_node") or "").strip()
    if selected and selected not in wf:
        return ["指定的输出节点不在工作流内"]
    images = [n.get("inputs", {}).get("image") for n in wf.values() if n["class_type"] == "LoadImage"]
    required = {TOKENS[v] for v in images if isinstance(v, str) and v in TOKENS}
    if any(isinstance(v, str) and v not in TOKENS and ("{{" in v or v.startswith("__UPLOADED_"))
           for v in images):
        return ["LoadImage 需要完整的参考图占位符，请核对名称，不要拼接目录或后缀"]
    if not required and len(images) == 1 and "image" in supplied:
        required.add("image")
    errors = [f"工作流缺少输入 {k}" for k in sorted(required - supplied)]
    errors.extend(f"工作流未绑定 {k}，请在相应 LoadImage 节点填写 {{{{{k}}}}}" for k in sorted(supplied - required))
    return errors
