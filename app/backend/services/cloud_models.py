"""按需同步 Gemini 模型目录，供模型中心与适配器读取。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, replace
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

import adapters
import safenet
import secret_store
from cloud_run import DEFAULT_GEMINI_BASE

RETIRED_CLOUD_MODELS = {"gemini-4-argon"}
_GEMINI_PROVIDERS = {"gemini", "google-gemini", "gemini-api", "nano-banana"}
_CACHE_SECONDS = 3600
_MODEL_CODE = re.compile(r"[A-Za-z0-9._-]{1,80}")
_EXCLUDED_MARKERS = ("tts", "live", "transcribe", "computer-use", "embedding", "aqa")
_MAX_RESPONSE_BYTES = 2_000_000
_MAX_PAGES = 20


class CloudModelSyncError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code


@dataclass(frozen=True)
class GeminiCloudModel:
    code: str
    label: str
    capability: str


@dataclass(frozen=True)
class _GeminiCatalog:
    identity: tuple[str, bytes]
    fetched_at: float
    models: tuple[GeminiCloudModel, ...]
    removed_retired: int


_cache: _GeminiCatalog | None = None


def is_retired_cloud_model(backend: str, provider: str, code: str) -> bool:
    return (backend == "cloud" and provider.strip().lower() in _GEMINI_PROVIDERS
            and code.strip().lower() in RETIRED_CLOUD_MODELS)


def cached_gemini_cloud_models() -> tuple[GeminiCloudModel, ...]:
    """读取上一份成功同步的快照，刷新失败时继续使用该快照。"""
    cache = _cache
    return cache.models if cache is not None else ()


def with_gemini_cloud_models(adapter: adapters.Adapter,
                             models: tuple[GeminiCloudModel, ...]) -> adapters.Adapter:
    if adapter.backend != "cloud" or adapter.code != "gemini" or not models:
        return adapter
    known = {spec.code for spec in adapter.models}
    discovered = tuple(
        adapters.ModelSpec(code=model.code, label=model.label,
                           note="由 Gemini 模型目录同步发现，参数与计价待核验。")
        for model in models if model.capability == adapter.capability and model.code not in known
    )
    return replace(adapter, models=adapter.models + discovered) if discovered else adapter


def _summary(source: str, models: tuple[GeminiCloudModel, ...] = (), *,
             added: int = 0, removed_retired: int = 0) -> dict:
    return {
        "added": added,
        "removed_retired": removed_retired,
        "total": len(models),
        "source": source,
        "models": [{"code": model.code, "label": model.label, "capability": model.capability}
                   for model in models],
    }


def _fetch_models(base: str, key: str) -> tuple[tuple[GeminiCloudModel, ...], int]:
    endpoint = f"{base}/v1beta/models"
    safenet.check_url(endpoint)
    models: dict[str, GeminiCloudModel] = {}
    retired: set[str] = set()
    seen_tokens: set[str] = set()
    query = {"pageSize": "100"}

    for _ in range(_MAX_PAGES):
        request = Request(f"{endpoint}?{urlencode(query)}", method="GET",
                          headers={"Accept": "application/json", "x-goog-api-key": key})
        with safenet.safe_urlopen(request, timeout=10) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ValueError("Gemini model list is too large")
        data = json.loads(raw)
        entries = data.get("models", []) if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise ValueError("Invalid Gemini model list")

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not name.startswith("models/"):
                continue
            code = name.removeprefix("models/")
            if not _MODEL_CODE.fullmatch(code):
                continue
            normalized = code.lower()
            if normalized in RETIRED_CLOUD_MODELS:
                retired.add(normalized)
                continue
            methods = entry.get("supportedGenerationMethods")
            if not isinstance(methods, list) or "generateContent" not in methods:
                continue
            if any(marker in normalized for marker in _EXCLUDED_MARKERS):
                continue
            capability = "image" if "-image" in normalized or "nano-banana" in normalized else "text"
            display_name = entry.get("displayName")
            label = display_name.strip() if isinstance(display_name, str) else ""
            models.setdefault(code, GeminiCloudModel(code, label or code, capability))

        token = data.get("nextPageToken", "")
        if token == "":
            return tuple(models.values()), len(retired)
        if not isinstance(token, str) or token in seen_tokens:
            raise ValueError("Invalid Gemini page token")
        seen_tokens.add(token)
        query["pageToken"] = token
    raise ValueError("Gemini model list has too many pages")


def sync_gemini_cloud_models(*, force: bool = False) -> dict:
    """从 Gemini 拿模型目录，同一端点和密钥一小时内复用结果。"""
    global _cache
    try:
        key, _ = secret_store.resolve("GEMINI_API_KEY")
    except (secret_store.SecretStoreUnavailable, secret_store.InvalidTag, ValueError, TypeError):
        raise CloudModelSyncError(424, "GEMINI_API_KEY 无法读取，请检查供应商密钥配置") from None
    if not key:
        return _summary("no_key")

    base = (os.environ.get("GEMINI_BASE_URL") or DEFAULT_GEMINI_BASE).strip().rstrip("/")
    identity = (base, hashlib.sha256(key.encode()).digest())
    cache = _cache
    if (not force and cache is not None and cache.identity == identity
            and time.monotonic() - cache.fetched_at < _CACHE_SECONDS):
        return _summary("cache", cache.models, removed_retired=cache.removed_retired)

    try:
        models, retired = _fetch_models(base, key)
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise CloudModelSyncError(424, "Gemini 无法验证供应商密钥") from None
        raise CloudModelSyncError(502, f"Gemini 模型目录返回 HTTP {exc.code}") from None
    except (TimeoutError, URLError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, TimeoutError):
            raise CloudModelSyncError(504, "同步 Gemini 模型目录超时") from None
        raise CloudModelSyncError(502, "无法连接 Gemini 模型目录") from None
    except (OSError, HTTPException, ValueError, RecursionError):
        raise CloudModelSyncError(502, "无法读取 Gemini 模型目录，请检查端点与网络") from None

    known = {(adapter.capability, spec.code) for adapter in adapters.ADAPTERS
             if adapter.backend == "cloud" and adapter.code == "gemini"
             for spec in adapter.models}
    known.update((model.capability, model.code) for model in cached_gemini_cloud_models())
    _cache = _GeminiCatalog(identity, time.monotonic(), models, retired)
    added = sum((model.capability, model.code) not in known for model in models)
    return _summary("gemini", models, added=added, removed_retired=retired)
