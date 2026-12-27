"""平台上传槽位与 ComfyUI 节点的显式映射。静态引擎文件名保持原样。"""
import json
import re

SLOTS = {"image": "__UPLOADED_IMAGE__", "image2": "__UPLOADED_IMAGE2__",
         "image3": "__UPLOADED_IMAGE3__", "last_frame_image": "__UPLOADED_LAST_FRAME_IMAGE__"}
TOKENS = {token: key for key, marker in SLOTS.items() for token in ("{{" + key + "}}", marker)}


def image_loaders(workflow: dict) -> dict:
    loaders = {}
    for key, node in workflow.items():
        if not isinstance(node, dict) or node.get("class_type") != "LoadImage":
            continue
        inputs = node.get("inputs")
        loaders[key] = inputs.get("image") if isinstance(inputs, dict) else None
    return loaders


def image_bindings(loaders: dict) -> dict[str, str]:
    """只识别平台上传槽位，静态文件和工作流自己携带的控制图不参与排序。"""
    return {key: TOKENS[value] for key, value in loaders.items() if isinstance(value, str) and value in TOKENS}


def image_output_slots(workflow: dict, bindings: dict[str, str]) -> dict[str, set[str]]:
    """沿 API 连线传播槽位，每个节点每槽只遍历一次。SaveImage 只认图像输入。"""
    saves = {key for key, node in workflow.items()
             if isinstance(node, dict) and node.get("class_type") == "SaveImage"}
    if not saves or not bindings:
        return {key: set() for key in saves}
    downstream: dict[str, list[str]] = {}
    for key, node in workflow.items():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        links = (inputs.get("images"),) if key in saves else inputs.values()
        for link in links:
            if (isinstance(link, list) and len(link) == 2 and isinstance(link[0], str)
                    and type(link[1]) is int and link[1] >= 0):
                downstream.setdefault(link[0], []).append(key)
    pending = [(key, slot) for key, slot in bindings.items() if isinstance(workflow.get(key), dict)
               and workflow[key].get("class_type") == "LoadImage"]
    reached: dict[str, set[str]] = {}
    while pending:
        key, slot = pending.pop()
        slots = reached.setdefault(key, set())
        if slot in slots:
            continue
        slots.add(slot)
        pending.extend((child, slot) for child in downstream.get(key, []))
    return {key: reached.get(key, set()) for key in saves}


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
    images = image_loaders(wf)
    bindings = image_bindings(images)
    if any(isinstance(v, str) and v not in TOKENS and ("{{" in v or v.startswith("__UPLOADED_"))
           for v in images.values()):
        return ["LoadImage 需要完整的参考图占位符，请核对名称，不要拼接目录或后缀"]
    if not bindings and len(images) == 1 and "image" in supplied:
        bindings[next(iter(images))] = "image"
    required = set(bindings.values())
    errors = [f"工作流缺少输入 {k}" for k in sorted(required - supplied)]
    errors.extend(f"工作流未绑定 {k}，请在相应 LoadImage 节点填写 {{{{{k}}}}}" for k in sorted(supplied - required))
    if not video and not errors and supplied and (outputs := image_output_slots(wf, bindings)):
        connected = {slot for slots in outputs.values() for slot in slots}
        errors.extend(f"工作流参考图 {slot} 未连接到 SaveImage 的成图路径" for slot in sorted(supplied - connected))
    return errors
