#!/usr/bin/env python3
"""本机常驻服务型引擎的一次 HTTP 调用（W-B，2026-11-06）。

为什么不直接在 worker 里 `urllib` 一把梭：那样这条调用就活在 worker 主进程里——
取消要另外搭一套、超时和 `WORKER_MAX_RUNTIME_SECONDS` 各算各的、日志要接进
`run.log` 也得再写一遍。`cloud_run.py` 已经把这形状跑通了一年（子进程读请求
JSON、写产物、写回执，worker 只用 `_pump` 盯着它），本机服务没有理由长第二套。

与云端那条的**两点不同**，都来自 2026-11-06 的目标机实测：

1. **产物在响应体的 base64 里**，不是一个要再去下载的 URL。Draw Things 的
   `txt2img` 应答顶层只有 `images` 一个键，`info`／`parameters` 都是空对象，
   所以外部读数（耗时、步数）只能自己算，别指望引擎告诉你。
2. **没有计费确认这一档**，但多了一道"当前模型对不对"的检查。这件事不能在这里做
   （这里看不到登记行），住在 `services.submit_job` 的闸门里；本脚本只负责
   把引擎此刻自述的 `model` 抄进回执，好让事后能对上账。

密钥一律不进这个文件：如果哪天真需要 `sharedSecret`，它从环境变量按**变量名**
取（`engine_instance.shared_secret_env`），值不落库、不进请求文件、不进日志。
"""
from __future__ import annotations

import base64
import json
import os
import re
import ssl
import sys
import time
import uuid
from http.client import HTTPException
from response_io import ResponseTooLarge, read_bounded
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from comfy_contract import SLOTS, image_bindings, image_loaders, image_output_slots
import imagetypes
import safenet
from log import receipt_text

POLL_HINT = 600     # 单次本机出图的上限（秒）。远小于 worker 的 7200 作业上限


# /object_info 包含整张节点规格表，普通回执和探测结果只需较小的预算。
MAX_OBJECT_INFO_BYTES = 16 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_HISTORY_BYTES = 4 * 1024 * 1024
# Draw Things 的 JSON 包含一张 base64 编码图片及少量元数据。
MAX_DRAW_RESPONSE_BYTES = 4 * ((imagetypes.MAX_IMAGE_BYTES + 2) // 3) + MAX_JSON_BYTES
COMFYUI_CHECKPOINT_LOADERS = {"CheckpointLoaderSimple": "ckpt_name", "UNETLoader": "unet_name"}
COMFYUI_LOADERS = {**COMFYUI_CHECKPOINT_LOADERS, "LoraLoaderModelOnly": "lora_name"}


def draw_things_model(options: object) -> str:
    if not isinstance(options, dict) or "model" not in options:
        raise ValueError("Draw Things /options 应为包含 model 的对象")
    model = options["model"]
    if model is not None and not isinstance(model, str):
        raise ValueError("Draw Things /options 的 model 应为字符串或 null")
    return model or ""


def _comfyui_headers(secret_env: str) -> dict[str, str]:
    headers = {"ngrok-skip-browser-warning": "1"}
    if secret_env:
        secret = (os.environ.get(secret_env) or "").strip()
        if not secret:
            raise ValueError(f"密钥环境变量 {secret_env} 没配或值为空")
        headers["Authorization"] = f"Bearer {secret}"
        headers["x-shared-secret"] = secret
    return headers


def _comfyui_get(url: str, headers: dict[str, str], timeout: float) -> bytes:
    safenet.check_url(url)
    return _safe_read_with_retry(lambda: Request(url, headers=headers, method="GET"),
                                 timeout=timeout, max_bytes=MAX_OBJECT_INFO_BYTES)


def _comfyui_model_options(node_info: dict, field: str) -> list | None:
    for group in ("required", "optional"):
        try:
            spec = node_info["input"][group][field]
        except (KeyError, TypeError):
            continue
        if isinstance(spec, list) and spec:
            if isinstance(spec[0], list):
                return spec[0]
            if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
                options = spec[1].get("options")
                if isinstance(options, list):
                    return options
    return None


def _comfyui_loader_models(endpoint: str, headers: dict[str, str], timeout: float,
                         loader: str) -> list[str]:
    field = COMFYUI_LOADERS[loader]
    optional = loader in ("UNETLoader", "LoraLoaderModelOnly")
    try:
        raw = _comfyui_get(f"{endpoint.rstrip('/')}/object_info/{loader}", headers, timeout)
    except HTTPError as exc:
        if optional and exc.code == 404:
            exc.close()
            return []
        raise
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"ComfyUI {loader} 响应不是有效的 JSON") from exc
    if optional and data == {}:
        return []  # 旧实例没有这个可选节点。
    options = _comfyui_model_options(data.get(loader, {}), field) if isinstance(data, dict) else None
    if options is None:
        raise ValueError(f"ComfyUI {loader} 响应缺少 {field} 选项")
    return [name for name in options if isinstance(name, str) and name.strip()]


def _comfyui_pick_model(names: list[str], loader: str) -> str | None:
    if loader == "UNETLoader":
        for keyword in (
            "flux-3-image-klein", "flux3-image-klein", "qwen_image_2.1_turbo", "qwen_image_2.1",
            "flux-2-klein-4b", "flux-2-klein", "z_image_bf16", "z_image_turbo", "z-image", "kontext",
        ):
            for name in names:
                if keyword in name.lower():
                    return name
        return names[0] if names else None
    anime_keywords = ("animagine", "illustrious", "noobai", "pony", "anime")
    for name in names:
        if any(keyword in name.lower() for keyword in anime_keywords):
            return name
    return next((name for name in names if name.lower().endswith(".safetensors")),
                names[0] if names else None)


def _safe_read_with_retry(
    make_request,
    *,
    timeout: float,
    retries: int = 3,
    delay: float = 0.6,
    max_bytes: int,
    handshake_only: bool = False,
) -> bytes:
    """读取操作可重试瞬断和超时。普通图片上传仅在 TLS 握手超时后重发。"""
    for attempt in range(retries):
        try:
            with safenet.safe_urlopen(make_request(), timeout=timeout) as resp:
                return read_bounded(resp, max_bytes)
        except (HTTPError, safenet.UnsafeTarget):
            raise
        except (URLError, OSError, HTTPException) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            if attempt + 1 >= retries or isinstance(reason, (ConnectionRefusedError, ssl.SSLCertVerificationError)):
                raise
            is_transient_handshake = (
                (safenet.is_transport_timeout(reason) and "handshake" in str(reason).lower())
                or isinstance(reason, (ssl.SSLError, ConnectionResetError, BrokenPipeError))
            )
            if handshake_only and not is_transient_handshake:
                raise
            time.sleep(delay * (attempt + 1))
    raise RuntimeError("unreachable")


def _comfyui_upload_image(endpoint: str, init_path: Path, headers: dict[str, str], timeout: int) -> str:
    boundary = f"----FastVideoComfy{uuid.uuid4().hex}"
    content = init_path.read_bytes()
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{init_path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + content + tail
    upload_url = endpoint + "/upload/image"
    safenet.check_url(upload_url)
    raw = _safe_read_with_retry(
        lambda: Request(
            upload_url,
            data=body,
            method="POST",
            headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
        ),
        timeout=timeout,
        max_bytes=MAX_JSON_BYTES,
        handshake_only=True,
    )
    data = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not data["name"]:
        raise ValueError("ComfyUI 上传回执缺少图片名称")
    return data["name"]


def _original_image_bindings(original: dict, current: dict, bindings: dict[str, str]) -> dict[str, str] | None:
    """恢复旧的多路输出时，不能把重建图中碰巧同号的节点当成原任务的上传槽位。"""
    old = image_loaders(original)
    explicit = image_bindings(old)
    if explicit:
        return explicit if set(explicit.values()) == set(bindings.values()) else None
    new = image_loaders(current)
    if len(old) == len(new) == len(bindings) == 1:
        return {next(iter(old)): next(iter(bindings.values()))}
    if old.keys() != new.keys() or any(old[key] != new[key] for key in new if key not in bindings):
        return None
    return bindings


def _comfyui_first_image(history_entry: dict, workflow: dict | None = None, *,
                         resume: bool = False, bindings: dict[str, str] | None = None) -> dict | None:
    outputs = history_entry.get("outputs") or {}
    status = history_entry.get("status", {})
    if not isinstance(status, dict) or not isinstance(outputs, dict) or not outputs:
        return None
    # 恢复任务时当前工作流可能已重新生成，节点编号以原任务为准。
    prompt = history_entry.get("prompt")
    graph = workflow if isinstance(workflow, dict) else {}
    if ((resume or not graph) and isinstance(prompt, list) and len(prompt) > 2
            and isinstance(prompt[2], dict) and prompt[2]):
        graph = prompt[2]
    bindings = bindings if bindings is not None else image_bindings(image_loaders(graph))
    saves = image_output_slots(graph, bindings)
    if len(saves) == 1:
        selected = next(iter(saves))
        if selected in outputs:
            outputs = {selected: outputs[selected]}
        else:
            # 旧引擎可能只回传一张图，且未提供原节点图或完整的节点编号。
            # 已知的其他节点、带预览或多图的回执都不能走这条例外。
            if prompt or len(outputs) != 1:
                return None
            key, node = next(iter(outputs.items()))
            images = node.get("images") if isinstance(node, dict) else None
            if not isinstance(images, list) or len(images) != 1 or (not resume and key in graph):
                return None
            inputs = graph[selected].get("inputs")
            if status.get("completed") and isinstance(inputs, dict) and "images" in inputs:
                return None
    elif saves and bindings:
        if resume and graph is not workflow and isinstance(workflow, dict):
            original = _original_image_bindings(graph, workflow, bindings)
            if not original:
                return None
            saves = image_output_slots(graph, original)
        # 多个成图优先覆盖全部参考图的节点。旧工作流分图输出时保留覆盖最多的分支和回执顺序。
        best = max(map(len, saves.values()))
        outputs = {key: node for key, node in outputs.items() if best and key in saves and len(saves[key]) == best}
    fallback = None
    for node_out in outputs.values():
        if not isinstance(node_out, dict):
            continue
        imgs = node_out.get("images")
        if not isinstance(imgs, list):
            continue
        for image in imgs:
            if not isinstance(image, dict) or not image.get("filename"):
                continue
            if image.get("type") == "output":
                return image
            if not image.get("type") and fallback is None:
                fallback = image  # 兼容省略 type 的历史回执，保持原顺序。
    return fallback


def _comfyui_prompt_in_queue(endpoint: str, prompt_id: str, headers: dict[str, str],
                             timeout: float) -> bool | None:
    url = f"{endpoint.rstrip('/')}/queue"
    try:
        safenet.check_url(url)
        with safenet.safe_urlopen(Request(url, headers=headers), timeout=timeout) as resp:
            queue = json.loads(read_bounded(resp, MAX_HISTORY_BYTES))
    except HTTPError as exc:
        exc.close()
        return None
    except (OSError, HTTPException, ValueError, RecursionError):
        return None
    if not isinstance(queue, dict):
        return None
    running, pending = queue.get("queue_running"), queue.get("queue_pending")
    if not isinstance(running, list) or not isinstance(pending, list):
        return None
    return any(isinstance(item, list) and len(item) >= 2 and str(item[1]) == prompt_id
               for group in (running, pending) for item in group)


def _valid_prompt_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) is not None


def _upload_controls(request: dict, workflow: dict, endpoint: str, receipt: Path,
                     headers: dict[str, str], timeout: int) -> None:
    """Only the worker can supply named maps, adjacent to this job's receipt."""
    paths = request.get("control_images")
    if paths is None:
        return
    allowed = ("openpose", "depth", "portrait", "detail", "repair")
    if (not isinstance(paths, dict) or not paths or not set(paths) <= set(allowed)
            or ("repair" in paths and (len(paths) != 1 or not request.get("init_image")))
            or ("detail" in paths and "portrait" not in paths)
            or ("portrait" in paths and (request.get("init_image") or not {"openpose", "depth"} & set(paths)))
            or not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1):[0-9]{1,5}", endpoint)):
        raise ValueError("控制图只能提交到本机 ComfyUI")
    if "repair" in paths:
        source = receipt.parent / "repair-source.png"
        if (request["init_image"] != str(source) or source.is_symlink() or not source.is_file()
                or source.stat().st_nlink != 1 or source.stat().st_size > 4 * 1024**2):
            raise ValueError("局部重绘输入文件不符合要求")
    targets = {}
    for key in allowed:
        matches = [n["inputs"] for n in workflow.values() if isinstance(n, dict)
                   and n.get("class_type") == "LoadImage" and isinstance(n.get("inputs"), dict)
                   and n["inputs"].get("image") == f"__CONTROL_{key}__"]
        if len(matches) != int(key in paths):
            raise ValueError("控制图占位与文件不匹配")
        if matches:
            path = receipt.parent / f"control-{key}.png"
            if (paths[key] != str(path) or path.is_symlink() or not path.is_file()
                    or path.stat().st_nlink != 1 or path.stat().st_size > 4 * 1024**2):
                raise ValueError("控制图位置或大小不符合要求")
            targets[key] = matches[0], path
    for inputs, path in targets.values():
        inputs["image"] = _comfyui_upload_image(endpoint, path, headers, timeout)


def _submit_comfyui(request: dict, workflow: dict, endpoint: str,
                    receipt_path: Path, headers: dict[str, str], timeout: int) -> tuple[str, list[str]] | int:
    selected: dict[str, str] = {}
    used_checkpoints: list[str] = []
    for node in workflow.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        ctype = node.get("class_type")
        if not isinstance(ctype, str) or ctype not in COMFYUI_CHECKPOINT_LOADERS:
            continue
        field = COMFYUI_CHECKPOINT_LOADERS[ctype]
        name = inputs.get(field)
        if name in (None, "", "__AUTO_CHECKPOINT__"):
            if ctype not in selected:
                try:
                    names = _comfyui_loader_models(endpoint, headers, timeout=min(timeout, 20), loader=ctype)
                    checkpoint = _comfyui_pick_model(names, ctype)
                except safenet.UnsafeTarget as exc:
                    return _finish(receipt_path, ok=False, code="unsafe_target", message=str(exc), endpoint=endpoint)
                except (OSError, HTTPException, ValueError, RecursionError) as exc:
                    return _finish(receipt_path, ok=False, code="comfyui_checkpoint_lookup_failed",
                                   message=f"查询 ComfyUI 已安装模型失败：{exc}", endpoint=endpoint)
                if checkpoint is None:
                    return _finish(
                        receipt_path, ok=False, code="comfyui_no_checkpoint",
                        message=f"ComfyUI {ctype} 没有可用模型，请安装该节点支持的权重",
                        endpoint=endpoint,
                    )
                selected[ctype] = checkpoint
            name = inputs[field] = selected[ctype]
        if isinstance(name, str) and name.strip() and name not in used_checkpoints:
            used_checkpoints.append(name)

    try:
        _upload_controls(request, workflow, endpoint, receipt_path, headers, timeout)
    except (OSError, HTTPException, ValueError, RecursionError) as exc:
        return _finish(receipt_path, ok=False, code="comfyui_control_failed",
                       message=f"上传控制图失败：{exc}", endpoint=endpoint)

    init_image = str(request.get("init_image") or "").strip()
    if init_image:
        init_path = Path(init_image)
        if not init_path.is_file():
            return _finish(receipt_path, ok=False, code="init_image_missing",
                           message="参考底图不存在", endpoint=endpoint)
        try:
            uploaded_name = _comfyui_upload_image(endpoint, init_path, headers, timeout)
        except (OSError, HTTPException, ValueError, RecursionError) as exc:
            return _finish(receipt_path, ok=False, code="comfyui_upload_failed",
                           message=f"上传参考底图到 ComfyUI 失败：{exc}", endpoint=endpoint)
        for node in workflow.values():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            if isinstance(inputs, dict) and node.get("class_type") == "LoadImage":
                if inputs.get("image") in ("__UPLOADED_IMAGE__", "{{image}}"):
                    inputs["image"] = uploaded_name

    for slot, source in (request.get("reference_images") or {}).items():
        nodes = [n["inputs"] for n in workflow.values() if n.get("class_type") == "LoadImage"
                 and n.get("inputs", {}).get("image") == SLOTS[slot]]
        if not nodes:
            return _finish(receipt_path, ok=False, code="comfyui_slot_missing", message=f"未绑定参考图 {slot}")
        try:
            name = _comfyui_upload_image(endpoint, Path(source), headers, timeout)
        except (OSError, HTTPException, ValueError) as exc:
            return _finish(receipt_path, ok=False, code="comfyui_upload_failed", message=f"上传 {slot} 失败：{exc}")
        for inputs in nodes:
            inputs["image"] = name

    prompt_url = endpoint + "/prompt"
    try:
        safenet.check_url(prompt_url)
    except safenet.UnsafeTarget as exc:
        return _finish(receipt_path, ok=False, code="unsafe_target", message=str(exc), endpoint=endpoint)
    payload_bytes = json.dumps(
        {"prompt": workflow, "client_id": request.get("client_id") or "fastvideo"},
        ensure_ascii=False,
    ).encode("utf-8")
    _write_receipt(receipt_path, {"ok": False, "error": "comfyui_submit_unconfirmed",
                                  "submission_uncertain": True})
    try:
        # 提交后丢失回执也可能已经入队。只有查询和下载可以安全重放。
        submit = Request(prompt_url, data=payload_bytes, method="POST",
                         headers={**headers, "Content-Type": "application/json", "Connection": "close"})
        with safenet.safe_urlopen(submit, timeout=timeout) as response:
            raw = read_bounded(response, MAX_JSON_BYTES)
        submitted = json.loads(raw.decode("utf-8", "replace"))
        if not isinstance(submitted, dict):
            raise ValueError("ComfyUI /prompt 应答必须是 JSON 对象")
    except HTTPError as exc:
        detail = _http_error_detail(exc)
        return _finish(receipt_path, ok=False, code="comfyui_submit_failed",
                       message=f"提交 ComfyUI /prompt 失败：HTTP {exc.code}", detail=detail,
                       secret=headers.get("x-shared-secret", ""),
                       endpoint=endpoint, submission_uncertain=exc.code >= 500 or exc.code == 408)
    except (URLError, OSError, HTTPException, ValueError, RecursionError) as exc:
        detail = f"{type(exc).__name__}: {exc}"
        return _finish(receipt_path, ok=False, code="comfyui_submit_failed",
                       message="未收到有效的 ComfyUI 提交回执，请先核对引擎队列，再决定是否重试。",
                       detail=detail, secret=headers.get("x-shared-secret", ""),
                       endpoint=endpoint, submission_uncertain=True)

    prompt_id = submitted.get("prompt_id")
    if not _valid_prompt_id(prompt_id):
        prompt_id = ""
    node_errors = submitted.get("node_errors")
    if node_errors:
        return _finish(receipt_path, ok=False, code="comfyui_node_error",
                       message=f"ComfyUI 工作流节点出错：{node_errors}", endpoint=endpoint,
                       secret=headers.get("x-shared-secret", ""),
                       prompt_id=prompt_id, checkpoints=used_checkpoints)
    if not prompt_id:
        return _finish(receipt_path, ok=False, code="comfyui_no_prompt_id",
                       message="ComfyUI /prompt 未返回有效任务 ID，请先核对引擎队列",
                       endpoint=endpoint, submission_uncertain=True)
    return prompt_id, used_checkpoints


def _run_comfyui(request: dict, endpoint: str, out_path: Path, receipt_path: Path) -> int:
    from comfy_meter import Meter

    meter = Meter() if request.get("measure_gpu") and request.get("media") == "video" else None
    if meter and isinstance(request.get("prior_gpu"), dict):
        meter.gpu = request["prior_gpu"]
    try:
        return _execute_comfyui(request, endpoint, out_path, receipt_path, meter)
    finally:
        if meter:
            meter.stop.set()


def _execute_comfyui(request, endpoint, out_path, receipt_path, meter) -> int:
    from comfy_meter import execution_ms

    def finish(path, **kwargs):
        if meter:
            kwargs["comfy_metrics"] = meter.snapshot()
        return _finish(path, **kwargs)

    started = time.monotonic()
    video = request.get("media") == "video"
    secret_env = (request.get("secret_env") or "").strip()
    timeout = int(request.get("timeout") or 120)
    poll_timeout = float(request.get("poll_timeout") or 600)
    poll_interval = max(0.02, float(request.get("poll_interval") or 0.8))
    if not endpoint:
        return finish(receipt_path, ok=False, code="endpoint_missing",
                       message="没有可用的 ComfyUI 端点（实例没登记或已停用）")
    try:
        headers = _comfyui_headers(secret_env)
    except ValueError as exc:
        return finish(receipt_path, ok=False, code="secret_env_missing", message=str(exc))

    absent_once = False
    check_resume_queue = "resume_prompt_id" in request
    prompt_id = request.get("resume_prompt_id")
    if check_resume_queue and not _valid_prompt_id(prompt_id):
        return finish(receipt_path, ok=False, code="comfyui_invalid_resume",
                       message="原 ComfyUI 任务 ID 无效，请核对引擎队列")
    used_checkpoints = request.get("resume_checkpoints") or []
    # 提交时占位符会被引擎返回的文件名覆盖，提前记下每个 LoadImage 所属槽位。
    workflow = request.get("workflow")
    bindings = image_bindings(image_loaders(workflow)) if not video and isinstance(workflow, dict) else {}
    image_meta: dict | None = None
    consecutive_errors = 0
    while True:
        if prompt_id is None:
            if not isinstance(workflow, dict) or not workflow:
                return finish(receipt_path, ok=False, code="workflow_missing",
                               message="ComfyUI workflow 定义为空")
            submitted = _submit_comfyui(request, workflow, endpoint, receipt_path, headers, timeout)
            if isinstance(submitted, int):
                return submitted
            prompt_id, used_checkpoints = submitted

        _write_receipt(receipt_path, {"ok": False, "error": "", "prompt_id": prompt_id,
                                     "engine": "comfyui", "checkpoints": used_checkpoints})
        history_url = f"{endpoint}/history/{prompt_id}"
        try:
            safenet.check_url(history_url)
        except safenet.UnsafeTarget as exc:
            return finish(receipt_path, ok=False, code="unsafe_target", message=str(exc), endpoint=endpoint)

        if meter:
            meter.start(endpoint, headers, prompt_id)
        deadline = time.monotonic() + poll_timeout
        while time.monotonic() <= deadline:
            try:
                with safenet.safe_urlopen(Request(history_url, headers=headers), timeout=timeout) as resp:
                    history_raw = json.loads(read_bounded(resp, MAX_HISTORY_BYTES))
                if not isinstance(history_raw, dict):
                    raise ValueError("ComfyUI /history 应为任务映射对象")
                entry = history_raw.get(prompt_id, {})
                if not isinstance(entry, dict):
                    raise ValueError("ComfyUI /history 的任务记录应为对象")
                status = entry.get("status", {})
                if (not isinstance(status, dict)
                        or ("status_str" in status and not isinstance(status["status_str"], str))
                        or ("completed" in status and not isinstance(status["completed"], bool))):
                    raise ValueError("ComfyUI /history 的 status 格式无效")
                consecutive_errors = 0
            except (ValueError, RecursionError) as exc:
                return finish(receipt_path, ok=False, code="comfyui_history_failed",
                               message=f"查询 ComfyUI /history 失败：{exc}", prompt_id=prompt_id)
            except (OSError, HTTPException) as exc:
                consecutive_errors += 1
                delay = min(15, poll_interval * consecutive_errors) if video else poll_interval
                if consecutive_errors >= (12 if video else 5) or time.monotonic() + delay > deadline:
                    return finish(receipt_path, ok=False, code="comfyui_history_failed",
                                   message=f"查询 ComfyUI /history 失败：{exc}", prompt_id=prompt_id)
                time.sleep(delay)
                continue
            if meter:
                meter.duration = execution_ms(status) or meter.duration
                if status.get("completed"):
                    meter.stop.set()
            if status.get("status_str") == "error":
                return finish(receipt_path, ok=False, code="comfyui_exec_error",
                               message="ComfyUI 工作流执行失败", prompt_id=prompt_id)
            if status.get("completed") is not False:
                if video:
                    from comfy_media import select_video

                    try:
                        image_meta = select_video(entry, request.get("output_node", ""))
                    except (ValueError, TypeError, AttributeError) as exc:
                        return finish(receipt_path, ok=False, code="comfyui_video_output",
                                       message=str(exc), prompt_id=prompt_id)
                    if not image_meta and status.get("completed"):
                        return finish(receipt_path, ok=False, code="comfyui_video_output",
                                       message="已完成但没有找到指定的 MP4 成品，请检查 SaveVideo", prompt_id=prompt_id)
                else:
                    image_meta = _comfyui_first_image(entry, workflow, bindings=bindings,
                                                      resume=prompt_id == request.get("resume_prompt_id"))
                    if not image_meta and (status.get("completed") or status.get("status_str") == "success"):
                        return finish(receipt_path, ok=False, code="comfyui_image_output",
                                       message="已完成但没有找到正式成图，请检查图像输出节点，临时预览不能作为成品",
                                       prompt_id=prompt_id, checkpoints=used_checkpoints)
                if image_meta is not None:
                    break
            if check_resume_queue and not entry:
                check_resume_queue = False
                if _comfyui_prompt_in_queue(endpoint, prompt_id, headers, timeout) is False:
                    if video:
                        # 任务可能刚出队，下一次查询复核历史，绝不自动重发视频。
                        check_resume_queue = True
                        if absent_once:
                            return finish(receipt_path, ok=False, code="comfyui_resume_lost",
                                           message="原视频任务已不在队列或历史中，核实后请新建作业", prompt_id=prompt_id)
                        absent_once = True
                        time.sleep(poll_interval)
                        continue
                    if not isinstance(request.get("workflow"), dict) or not request["workflow"]:
                        return finish(receipt_path, ok=False, code="comfyui_resume_lost",
                                       message="原 ComfyUI 任务已不在队列或历史中，请重新发起生成")
                    prompt_id = None
                    break
            time.sleep(poll_interval)
        if prompt_id is not None:
            break

    if image_meta is None:
        return finish(receipt_path, ok=False, code="comfyui_timeout",
                       message="等待 ComfyUI 超时，可重试继续查询原任务", prompt_id=prompt_id,
                       checkpoints=used_checkpoints)

    transfer_start = time.monotonic()
    view_qs = urlencode({
        "filename": str(image_meta.get("filename") or ""),
        "subfolder": str(image_meta.get("subfolder") or ""),
        "type": str(image_meta.get("type") or "output"),
    })
    view_url = f"{endpoint}/view?{view_qs}"
    limit = 128 * 1024**2 if video else imagetypes.MAX_IMAGE_BYTES
    try:
        safenet.check_url(view_url)
        blob = _safe_read_with_retry(
            lambda: Request(view_url, headers=headers),
            timeout=timeout,
            retries=3,
            delay=5.0,
            max_bytes=limit,
        )
    except ResponseTooLarge as exc:
        return finish(receipt_path, ok=False, code="comfyui_video_too_large" if video else "comfyui_image_too_large",
                       message=str(exc), prompt_id=prompt_id)
    except (HTTPError, URLError, OSError, HTTPException, ValueError) as exc:
        return finish(receipt_path, ok=False, code="comfyui_view_failed",
                       message=f"回收 ComfyUI 产物失败：{exc}", prompt_id=prompt_id)

    if video:
        if meter:
            meter.transfer = round((time.monotonic() - transfer_start) * 1000)
        from comfy_media import receive_video

        try:
            info = receive_video(out_path, blob)
        except (ValueError, OSError) as exc:
            return finish(receipt_path, ok=False, code="comfyui_invalid_video",
                           message=str(exc), prompt_id=prompt_id)
        return finish(receipt_path, ok=True, code="", message="", engine="comfyui", prompt_id=prompt_id,
                       latency_ms=int((time.monotonic() - started) * 1000), bytes=len(blob),
                       checkpoints=used_checkpoints, filename=image_meta["filename"], response_meta=info)

    if len(blob) < 64:
        return finish(receipt_path, ok=False, code="empty_image",
                       message=f"ComfyUI 回收图像只有 {len(blob)} 字节", prompt_id=prompt_id)
    if imagetypes.sniff(bytes(blob[:32])) is None:
        return finish(receipt_path, ok=False, code="comfyui_view_failed",
                       message="ComfyUI /view 返回的内容不是有效图片", prompt_id=prompt_id)
    tmp = out_path.with_suffix(out_path.suffix + ".part")
    tmp.write_bytes(blob)
    tmp.replace(out_path)
    latency_ms = int((time.monotonic() - started) * 1000)
    return finish(
        receipt_path,
        ok=True,
        code="",
        message="",
        engine="comfyui",
        checkpoint=used_checkpoints[0] if used_checkpoints else "",
        checkpoints=used_checkpoints,
        prompt_id=prompt_id,
        latency_ms=latency_ms,
        bytes=len(blob),
        filename=str(image_meta.get("filename") or ""),
    )


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: engine_http_run.py <request.json>", flush=True)
        return 2
    request_path = Path(sys.argv[1])
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"receipt_error 请求文件读不出来：{exc}", flush=True)
        return 2

    endpoint = (request.get("endpoint") or "").rstrip("/")
    out_path = Path(request["output"])
    receipt_path = Path(request["receipt"])
    if request.get("engine") == "comfyui":
        return _run_comfyui(request, endpoint, out_path, receipt_path)

    path = request.get("path") or "/sdapi/v1/txt2img"
    body = dict(request.get("body") or {})
    secret_env = (request.get("secret_env") or "").strip()

    if not endpoint:
        return _finish(receipt_path, ok=False, code="endpoint_missing",
                       message="没有可用的引擎端点（实例没登记或已停用）")

    init_image = str(request.get("init_image") or "").strip()
    if init_image:
        init_path = Path(init_image)
        if not init_path.is_file():
            return _finish(receipt_path, ok=False, code="init_image_missing",
                           message="参考底图不存在", endpoint=endpoint, path=path)
        body["init_images"] = [base64.b64encode(init_path.read_bytes()).decode("ascii")]
        if path == "/sdapi/v1/txt2img":
            path = "/sdapi/v1/img2img"

    payload = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if secret_env:
        # 只按变量名取；名字本身可以进日志，值永远不进。
        secret = os.environ.get(secret_env, "")
        if not secret:
            return _finish(receipt_path, ok=False, code="secret_env_missing",
                           message=f"环境变量 {secret_env} 没有值；"
                                   "该填变量名而不是值，且值只放进程环境")
        headers["Authorization"] = f"Bearer {secret}"

    url = endpoint + path
    started = time.perf_counter()
    # **拼出来的 URL 也要过地址闸**（2026-11-09 外部审查第 7 条）。
    #
    # 原来只有 `cloud_run._download` 调 `check_url`，这条路径一次都没有：
    # `endpoint` 来自实例配置、`path` 来自代码，单看都可信，但**拼起来的字符串**
    # 才是真正要发出去的地址。`safenet.safe_urlopen` 只关重定向跟随、
    # **不校验目标**，所以"用了 safe_urlopen"不等于"目标可信"。
    # 这条请求会带 `Authorization: Bearer <sharedSecret>`，落错地方就是交密钥。
    try:
        safenet.check_url(url)
    except safenet.UnsafeTarget as exc:
        return _finish(receipt_path, ok=False, code="unsafe_engine_url",
                       message=f"{url} 不可信：{exc}",
                       latency_ms=int((time.perf_counter() - started) * 1000))
    try:
        req = Request(url, data=payload, headers=headers, method="POST")
        # 不跟随重定向：这条请求可能带 `Authorization: Bearer <真实 sharedSecret>`，
        # 而 urllib 跟随 3xx 会把请求头一起带到新地址。UnsafeTarget 是 ValueError
        # 子类，必须排在最前面接住，否则会落到下面的网络分支被说成"连不上"。
        with safenet.safe_urlopen(
                req, timeout=float(request.get("timeout") or POLL_HINT)) as resp:
            raw = read_bounded(resp, MAX_DRAW_RESPONSE_BYTES)
    except safenet.UnsafeTarget as exc:
        return _finish(receipt_path, ok=False, code="unsafe_redirect",
                       message=f"{url} 没有发出请求：{exc}",
                       latency_ms=int((time.perf_counter() - started) * 1000))
    except HTTPError as exc:
        # 422 是这个服务最有信息量的一种失败：它会把不认识的键原样点名。
        detail = _http_error_detail(exc)
        return _finish(receipt_path, ok=False, code=f"http_{exc.code}",
                       message=f"{url} 返回 {exc.code}", detail=detail, secret=os.environ.get(secret_env, ""),
                       latency_ms=int((time.perf_counter() - started) * 1000))
    except ResponseTooLarge as exc:
        return _finish(receipt_path, ok=False, code="response_too_large", message=str(exc))
    except (URLError, OSError, HTTPException) as exc:
        return _finish(receipt_path, ok=False, code="engine_unreachable",
                       message=f"{url} 连不上：{getattr(exc, 'reason', exc)}")

    latency_ms = int((time.perf_counter() - started) * 1000)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return _finish(receipt_path, ok=False, code="bad_json",
                       message=f"{url} 的应答不是 JSON", latency_ms=latency_ms)

    images = data.get("images") if isinstance(data, dict) else None
    if not isinstance(images, list) or not images:
        # 没有图就是失败，不写空文件冒充产物——worker 那条"退出码 0 但没有合法
        # 产物"的红线在这里同样成立（runners.verify 只会认魔数与大小）。
        return _finish(receipt_path, ok=False, code="no_image",
                       message="服务返回成功但 images 是空的", latency_ms=latency_ms)
    try:
        blob = base64.b64decode(images[0])
    except (ValueError, TypeError) as exc:
        return _finish(receipt_path, ok=False, code="bad_base64",
                       message=f"images[0] 解不出 base64：{exc}", latency_ms=latency_ms)
    if len(blob) < 64:
        return _finish(receipt_path, ok=False, code="empty_image",
                       message=f"解出来的图只有 {len(blob)} 字节", latency_ms=latency_ms)

    tmp = out_path.with_suffix(out_path.suffix + ".part")
    tmp.write_bytes(blob)
    tmp.replace(out_path)              # 原子落盘：不留半截产物

    # 顺手回读一次自述，把"当时引擎选的是哪一档权重"钉在回执里。
    # 这一步失败不影响作业成败——它是账，不是闸门（闸门在 submit_job）。
    engine_model = ""
    try:
        with safenet.safe_urlopen(Request(endpoint + "/sdapi/v1/options", headers=headers),
                                  timeout=10) as resp:
            engine_model = draw_things_model(json.loads(read_bounded(resp, MAX_JSON_BYTES)))
    except (OSError, HTTPException, ValueError, RecursionError):
        # 含 safenet.UnsafeTarget（ValueError 子类）：这一步是账不是闸门，
        # 被重定向拦下就留空 engine_model，不让整个作业失败。
        pass

    return _finish(receipt_path, ok=True, code="", message="",
                   latency_ms=latency_ms, bytes=len(blob),
                   mode=("img2img" if init_image else "txt2img"),
                   engine_model=engine_model, requested_model=body.get("model") or "",
                   response_keys=sorted(data.keys()))



def _http_error_detail(exc: HTTPError) -> str:
    try:
        return exc.read(1600).decode("utf-8", "replace")
    except (OSError, HTTPException, ValueError):
        return ""
    finally:
        exc.close()


def _write_receipt(path: Path, receipt: dict) -> None:
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _finish(receipt_path: Path, *, ok: bool, code: str, message: str,
            secret: str = "", **extra) -> int:
    message = receipt_text(message, (secret,))
    if "detail" in extra:
        extra["detail"] = receipt_text(extra["detail"], (secret,))
    receipt = {"ok": ok, "error": ("" if ok else code),
               "message": message, **extra}
    _write_receipt(receipt_path, receipt)
    print(("ok" if ok else f"error {code}") + f" {message}"[:400], flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
