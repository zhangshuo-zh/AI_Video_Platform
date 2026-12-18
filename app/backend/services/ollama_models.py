"""Ollama 实例与模型资格。列表探测、资产文本、看图使用各自的超时与传输。"""
import re
from collections.abc import Iterable, Iterator
from urllib.parse import urlsplit

import adapters

_VISION_MODEL = re.compile(r"(?:qwen[\w.]*-?vl|vision|llava|minicpm-v|gemma3(?!n)|pixtral|internvl|moondream)", re.I)
OLLAMA_ROUTE = ("text", "local", "ollama")


def enabled_endpoints(instances: Iterable) -> Iterator[str]:
    seen: set[str] = set()
    for inst in instances:
        if inst["engine_code"] != "ollama" or not inst["enabled"]:
            continue
        endpoint = str(inst["endpoint"] or "").strip().rstrip("/")
        if not endpoint or endpoint in seen:
            continue
        try:
            parsed = urlsplit(endpoint)
            if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.port == 0
                    or parsed.username is not None or parsed.query or parsed.fragment):
                continue
        except ValueError:
            continue
        seen.add(endpoint)
        yield endpoint


def model_key(name: str) -> str:
    """Ollama 把省略标签的名字解释成 :latest，禁用与匹配必须对称。"""
    model = name.strip()
    return model.removesuffix(":latest") if model.rsplit("/", 1)[-1].count(":") == 1 else model


class OllamaCatalog:
    def __init__(self, registrations: Iterable, *, vision: bool = False):
        self.vision = vision
        self.disabled = {
            model_key(row["model_code"]) for row in registrations
            if not row["enabled"] and self.matches_route(row["capability"], row["backend"], row["provider"])
        }

    @staticmethod
    def matches_route(capability: str, backend: str, provider: str) -> bool:
        if (capability, backend) != OLLAMA_ROUTE[:2]:
            return False
        adapter = adapters.find(capability, backend, provider)
        return adapter is not None and adapter.code == OLLAMA_ROUTE[2]

    def rejection(self, model: str) -> str:
        name = model_key(model)
        if not name:
            return "名称为空"
        if name in self.disabled:
            return "已在模型中心禁用"
        if "embed" in name.lower():
            return "属于嵌入模型，无法生成文本"
        if self.vision and not _VISION_MODEL.search(name):
            return "未识别为看图模型"
        return ""

    def names(self, models: object, *, from_tags: bool = False) -> Iterator[str]:
        # 引擎探测返回名称列表，/api/tags 返回含 name 的对象列表。
        if not isinstance(models, (tuple, list)):
            return
        for item in models:
            if from_tags and not isinstance(item, dict):
                continue
            name = item.get("name") if isinstance(item, dict) else item
            if isinstance(name, str) and not self.rejection(name):
                yield name.strip()
