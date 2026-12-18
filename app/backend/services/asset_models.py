"""资产文本与看图通道共用的模型准入。"""
from collections.abc import Iterable

import adapters
from repositories.model_center import model_center

from .asset_vision_transport import _VisionError
from .cloud_models import is_retired_cloud_model
from .ollama_models import OllamaCatalog, model_key


def _checked_cloud_model(provider: str, model: str) -> str:
    """可用已配置密钥的未登记模型，显式选择和默认模型均不得绕过停用登记。"""
    adapter = adapters.find("text", "cloud", provider)
    alternatives = (adapter.code, *adapter.aliases) if adapter else ()
    registration = model_center.resolve_registration(("text", "cloud", provider, model), alternatives)
    if ((registration is not None and not registration["enabled"])
            or is_retired_cloud_model("cloud", provider, model)):
        raise _VisionError(422, f"云端模型「{provider} / {model}」已停用，请重新选择")
    return model


class OllamaOffline(_VisionError):
    """仅实例不可达时，允许启用了云端候选的调用方继续。"""


def select_model(listings: Iterable[tuple[str, object]], requested: str | None,
                 *, vision: bool = False) -> tuple[str, str]:
    """按需读取各在线实例的 tags，保留服务端原名，显式指定时不退到其他模型。"""
    catalog = OllamaCatalog(model_center.registrations(), vision=vision)
    if requested and (reason := catalog.rejection(requested)):
        raise _VisionError(422, f"指定的 Ollama 模型「{requested}」{reason}，请重新选择")
    online = False
    for endpoint, tags in listings:
        online = True
        for name in catalog.names(tags.get("models") if isinstance(tags, dict) else None, from_tags=True):
            if not requested or model_key(name) == model_key(requested):
                return endpoint, name
    if online and requested:
        raise _VisionError(422, f"已启用的 Ollama 实例中未找到指定模型「{requested}」，请确认模型名称或先拉取该模型")
    kind = "看图" if vision else "文本"
    message = f"未找到可用的 Ollama {kind}模型，请检查已启用的实例、模型或手动切换云端通道"
    if online:
        raise _VisionError(503, message)
    raise OllamaOffline(503, message, unavailable=True)
