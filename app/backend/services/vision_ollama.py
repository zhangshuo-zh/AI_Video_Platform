"""资产看图和成片质检共用的 Ollama 图像对话。质检只使用显式选定的本机权重。"""
from __future__ import annotations

import hashlib
import re
import time
from contextlib import contextmanager
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from repositories.engine_instances import engine_instances
from repositories.model_center import model_center

from .asset_vision_transport import _VisionError, _request
from .ollama_models import OllamaCatalog, enabled_endpoints

VISION_CREDENTIAL = re.compile(r"\b(?:authorization\s*[:=]|bearer\s+|sk-[a-z0-9_-]{12,})", re.I)
_SLOTS = BoundedSemaphore(4)


@contextmanager
def vision_slot():
    if not _SLOTS.acquire(blocking=False):
        raise _VisionError(503, "当前看图任务较多，请稍后重试")
    try:
        yield
    finally:
        _SLOTS.release()


def vision_message_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part["text"] for part in value if isinstance(part, dict)
                         and part.get("type") == "text" and isinstance(part.get("text"), str))
    return ""


def ollama_vision_chat(endpoint: str, model: str, images: list[str], instruction: str, deadline: float,
         *, schema: dict | None = None, request=None) -> str:
    strict = schema is not None
    messages = [{"role": "user", "content": instruction, "images": images}]
    if strict and "qwen3-vl" in model.lower():
        # 部分 Qwen3-VL 模板即使 think=false 也会耗尽输出预算。预填响应开头让模板直接生成结构化结论。
        messages.append({"role": "assistant", "content": "JSON:\n"})
    result = (request or _request)(endpoint + "/api/chat", label="Ollama", deadline=deadline,
                                    idle=115 if strict else 50, direct=strict, body={
        "model": model, "messages": messages,
        "format": schema or "json", "think": False, "stream": False,
        "options": ({"num_ctx": 10240 if len(images) > 5 else 8192, "seed": 42,
                     "temperature": 0.1, "num_predict": 900, "repeat_penalty": 1.1} if strict else
                    {"temperature": 0.15, "num_predict": 1800}),
    })
    if (not isinstance(result, dict) or result.get("done") is False or result.get("done_reason") == "length"
            or strict and (result.get("done") is not True or result.get("model") != model)):
        raise _VisionError(502, "Ollama 返回未完成或模型不符，请检查所选模型")
    message = result.get("message")
    return vision_message_text(message.get("content") if isinstance(message, dict) else None)


def local_vision_models() -> dict[str, tuple[str, str]]:
    """只访问已启用的回环地址。选择键同时绑定实例、名称和权重摘要，不接受客户端 URL。"""
    deadline = time.monotonic() + 6
    catalog = OllamaCatalog(model_center.registrations(), vision=True)
    options: dict[str, tuple[str, str]] = {}
    for endpoint in enabled_endpoints(engine_instances.instances()):
        parsed = urlsplit(endpoint)
        if parsed.hostname not in ("127.0.0.1", "::1", "localhost") or parsed.path:
            continue
        if parsed.hostname == "localhost":
            endpoint = parsed._replace(netloc="127.0.0.1" + (f":{parsed.port}" if parsed.port else "")).geturl()
        try:
            result = _request(endpoint + "/api/tags", label="Ollama", deadline=deadline, idle=1.5, direct=True)
        except _VisionError:
            continue
        models = result.get("models") if isinstance(result, dict) else None
        if not isinstance(models, list):
            continue
        for item in models:
            if not isinstance(item, dict) or item.get("remote_model") or item.get("remote_host"):
                continue
            name, digest = item.get("name"), item.get("digest")
            if (not isinstance(name, str) or not re.fullmatch(r"[\w./:-]{1,160}", name)
                    or "cloud" in name.lower() or catalog.rejection(name)
                    or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                    or not isinstance(item.get("size"), int) or item["size"] <= 0):
                continue
            key = hashlib.sha256(f"{endpoint}\n{name}\n{digest}".encode()).hexdigest()
            options[key] = (endpoint, name)
    return options


def checked_local_vision(key: str, deadline: float) -> tuple[str, str]:
    choice = local_vision_models().get(key)
    if not choice:
        raise _VisionError(409, "所选本机模型已变化或不可用，请重新打开智能视觉质检")
    endpoint, name = choice
    info = _request(endpoint + "/api/show", label="Ollama", deadline=deadline,
                    idle=6, direct=True, body={"model": name})
    if (not isinstance(info, dict) or info.get("remote_model") or info.get("remote_host")
            or not isinstance(info.get("capabilities"), list) or "vision" not in info["capabilities"]):
        raise _VisionError(422, "未能确认所选权重支持本机视觉推理，请检查 Ollama 与模型版本")
    return choice
