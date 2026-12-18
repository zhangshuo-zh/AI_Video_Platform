"""按发给本机模型的证据结构校验回执。整帧、局部共用，不接收额外字段。"""
from __future__ import annotations

import json
import re

from services.asset_vision_transport import _VisionError
from services.vision_ollama import VISION_CREDENTIAL

STATES = ["clear", "risk", "unclear"]
# 保守识别模型明确承认证据缺失的几类表述。「未出现变化」本身不表示对象缺席。
UNSEEN = re.compile(
    r"未出现(?:[在于]|[，。；、]|$)|不在画面|未[被能]?(?:拍到|入镜|出镜)|不可见|看不[到清]|不清晰|"
    r"无法(?:看清|确认|辨认|判断|确定)|推测|根据.{0,12}逻辑|证据不足"
)
HIDDEN_FACE = re.compile(r"背影|背对|无面部细节|脸部被遮|面部被遮|帽檐遮住|五官模糊")


_CHANGE = re.compile(
    r"变化明显|变化显著|均变化|明显差异|差异明显|明显不同|类别不符|结构不符|不匹配|不一致|前后矛盾|存在(?:明显)?(?:矛盾|冲突)"
)
_NEGATED = re.compile(
    r"(?:没有|并非|未发现|未出现|未见|未|无|不)(?:明显差异|明显不同|不同|不一致|不匹配|前后矛盾|存在(?:明显)?(?:矛盾|冲突))"
)


def contradicts_clear(text):
    """只标记直接冲突表述，排除常见的否定句式。"""
    return bool(_CHANGE.search(_NEGATED.sub("", text)))


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("模型重复填写了同一字段")
    return fields


def _value(value, rule):
    if "enum" in rule:
        # bool 和 1.0 在 Python 能匹配整数 1，协议只接受整数帧号。
        if rule["type"] == "integer" and type(value) is not int:
            raise ValueError
        if value not in rule["enum"]:
            raise ValueError
        return value
    if (not isinstance(value, str) or not rule["minLength"] <= len(value.strip()) <= rule["maxLength"]
            or value.strip() == "用实际观察替代此说明"
            or VISION_CREDENTIAL.search(value) or re.search(r"[\x00-\x08\ud800-\udfff]", value)):
        raise ValueError
    return " ".join(value.split())


def read_items(text: str, schema: dict) -> dict:
    """仅处理视觉质检里的必填文本、枚举及整数帧号，不做类型转换。"""
    try:
        if not isinstance(text, str) or len(text) > 8192 or VISION_CREDENTIAL.search(text):
            raise ValueError
        obj = json.loads(text, object_pairs_hook=_unique)
        if not isinstance(obj, dict) or obj.keys() != schema["properties"].keys():
            raise ValueError
        for code, item in obj.items():
            fields = schema["properties"][code]["properties"]
            if not isinstance(item, dict) or item.keys() != fields.keys():
                raise ValueError
            for name, rule in fields.items():
                item[name] = _value(item[name], rule)
        return obj
    except (ValueError, RecursionError):
        raise _VisionError(502, "视觉模型未给出完整的逐项证据，本组未保存，请换模型或重试") from None
