"""同步云端模型登记，并发布供 API 与 Worker 共读的 Gemini 模型目录。"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

import adapters
import config
import safenet
import secret_store
from cloud_run import DEFAULT_GEMINI_BASE
from repositories.model_center import model_center

_RETIRED_BY_PROVIDER = {"gemini": {"gemini-4-argon"},
                        "volcengine": {"doubao-seedream-5-0-260128"}}
RETIRED_CLOUD_MODELS = set().union(*_RETIRED_BY_PROVIDER.values())
_RETIRED_KEYS = {
    provider: {(name, code) for adapter in adapters.ADAPTERS
               if adapter.backend == "cloud" and adapter.code == provider
               for name in (adapter.code, *adapter.aliases) for code in codes}
    for provider, codes in _RETIRED_BY_PROVIDER.items()
}
_CACHE_SECONDS = 3600
_MODEL_CODE = re.compile(r"[A-Za-z0-9._-]{1,80}")
_EXCLUDED_MARKERS = (
    "tts", "live", "transcribe", "computer-use", "embedding", "aqa",
    "lyria", "robotics", "antigravity", "deep-research", "gemini-omni", "gemma-",
)
_MAX_RESPONSE_BYTES = 2_000_000
_MAX_PAGES = 20
_SYNC_SECONDS = 12.0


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
    identity: str
    fetched_at: float
    models: tuple[GeminiCloudModel, ...]
    removed_retired: int


def _snapshot_path() -> Path:
    db = config.DB_PATH
    return db.with_name(f".{db.name}.gemini-models.json")


def _credentials() -> tuple[str, str, str]:
    key = _sync_key("GEMINI_API_KEY")
    base = (os.environ.get("GEMINI_BASE_URL") or DEFAULT_GEMINI_BASE).strip().rstrip("/")
    identity = hashlib.sha256(f"{base}\0{key}".encode()).hexdigest()
    return base, key, identity


def _load_snapshot(path: Path) -> _GeminiCatalog | None:
    try:
        with path.open("rb") as source:
            raw = source.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            return None
        value = json.loads(raw)
        models = tuple(GeminiCloudModel(**row) for row in value["models"])
        if not all(_MODEL_CODE.fullmatch(model.code) and isinstance(model.label, str)
                   and model.capability in ("image", "text")
                   and model.code.lower() not in RETIRED_CLOUD_MODELS for model in models):
            return None
        return _GeminiCatalog(value["identity"], float(value["fetched_at"]),
                              models, int(value["removed_retired"]))
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return None


def _save_snapshot(path: Path, catalog: _GeminiCatalog) -> None:
    raw = json.dumps(asdict(catalog), ensure_ascii=False).encode()
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("Gemini snapshot exceeds its size budget")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            output.write(raw)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _time_left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


@contextmanager
def _sync_lock(path: Path, deadline: float) -> Iterator[None]:
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        while True:
            left = _time_left(deadline)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(min(left, 0.05))
        yield
    finally:
        os.close(fd)


def is_retired_cloud_model(backend: str, provider: str, code: str) -> bool:
    key = (provider.strip().lower(), code.strip().lower())
    return backend == "cloud" and any(key in keys for keys in _RETIRED_KEYS.values())


def cached_gemini_cloud_models() -> tuple[GeminiCloudModel, ...]:
    """读取上一份成功同步的快照，刷新失败时继续使用该快照。"""
    cache = _load_snapshot(_snapshot_path())
    if cache is None:
        return ()
    try:
        _, key, identity = _credentials()
    except (CloudModelSyncError, ValueError):
        return ()
    return cache.models if key and cache.identity == identity else ()


def _fallback_spec(adapter: adapters.Adapter, code: str) -> tuple[tuple[adapters.Param, ...], tuple[adapters.Price, ...]]:
    if not adapter.models:
        return (), ()
    lower = code.lower()
    match = next((m for m in adapter.models if "pro" in lower and "pro" in m.code.lower()), None)
    if match is None and "lite" in lower:
        match = next((m for m in adapter.models if "lite" in m.code.lower()), None)
    base_spec = match or adapter.models[0]
    return base_spec.params, base_spec.prices


def with_gemini_cloud_models(adapter: adapters.Adapter,
                             models: tuple[GeminiCloudModel, ...]) -> adapters.Adapter:
    if adapter.backend != "cloud" or adapter.code != "gemini" or not models:
        return adapter
    known = {spec.code for spec in adapter.models}
    discovered = []
    for model in models:
        if model.capability != adapter.capability or model.code in known:
            continue
        params, prices = _fallback_spec(adapter, model.code)
        discovered.append(adapters.ModelSpec(
            code=model.code,
            label=model.label,
            params=params,
            prices=prices,
            note="由 Gemini 模型目录同步发现，参数与参考计价继承自同系列基准档。",
        ))
    return replace(adapter, models=adapter.models + tuple(discovered)) if discovered else adapter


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


def _fetch_models(base: str, key: str, deadline: float) -> tuple[tuple[GeminiCloudModel, ...], int]:
    endpoint = f"{base}/v1beta/models"
    safenet.check_url(endpoint)
    models: dict[str, GeminiCloudModel] = {}
    retired: set[str] = set()
    seen_tokens: set[str] = set()
    query = {"pageSize": "100"}

    for _ in range(_MAX_PAGES):
        request = Request(f"{endpoint}?{urlencode(query)}", method="GET",
                          headers={"Accept": "application/json", "x-goog-api-key": key})
        raw = bytearray()
        with safenet.safe_urlopen(request, timeout=min(10, _time_left(deadline))) as response:
            while len(raw) <= _MAX_RESPONSE_BYTES:
                _time_left(deadline)
                chunk = response.read1(min(65536, _MAX_RESPONSE_BYTES + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
        _time_left(deadline)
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


def _sync_key(name: str) -> str:
    try:
        return secret_store.resolve(name)[0]
    except (sqlite3.Error, secret_store.SecretStoreUnavailable, secret_store.InvalidTag, ValueError, TypeError):
        raise CloudModelSyncError(424, f"{name} 无法读取，请检查供应商密钥配置") from None


def sync_gemini_cloud_models(*, force: bool = False) -> dict:
    """跨 API 进程和 Worker 发布成功快照，同一身份的并发刷新复用结果。"""
    deadline = time.monotonic() + _SYNC_SECONDS
    path = _snapshot_path()
    _, key, identity = _credentials()
    if not key:
        return _summary("no_key")
    observed = _load_snapshot(path)
    if not force and observed and observed.identity == identity and _is_fresh(observed):
        return _summary("cache", observed.models, removed_retired=observed.removed_retired)

    try:
        with _sync_lock(path.with_suffix(".lock"), deadline):
            base, key, identity = _credentials()
            if not key:
                return _summary("no_key")
            current = _load_snapshot(path)
            if (current and current.identity == identity and _is_fresh(current)
                    and (not force or current != observed)):
                return _summary("cache", current.models, removed_retired=current.removed_retired)
            models, retired = _fetch_models(base, key, deadline)
            _, _, current_identity = _credentials()
            if current_identity != identity:
                raise CloudModelSyncError(409, "Gemini 配置已变化，请重新同步目录")
            known = {(adapter.capability, spec.code) for adapter in adapters.ADAPTERS
                     if adapter.backend == "cloud" and adapter.code == "gemini"
                     for spec in adapter.models}
            if current and current.identity == identity:
                known.update((model.capability, model.code) for model in current.models)
            _time_left(deadline)
            _save_snapshot(path, _GeminiCatalog(identity, time.time(), models, retired))
            added = sum((model.capability, model.code) not in known for model in models)
            return _summary("gemini", models, added=added, removed_retired=retired)
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise CloudModelSyncError(424, "Gemini 无法验证供应商密钥") from None
        raise CloudModelSyncError(502, f"Gemini 模型目录返回 HTTP {exc.code}") from None
    except (OSError, HTTPException, ValueError, RecursionError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if safenet.is_transport_timeout(reason):
            raise CloudModelSyncError(504, "同步 Gemini 模型目录超时") from None
        if isinstance(exc, URLError):
            raise CloudModelSyncError(502, "无法连接 Gemini 模型目录") from None
        raise CloudModelSyncError(502, "无法读取 Gemini 模型目录，请检查端点与网络") from None



def _is_fresh(catalog: _GeminiCatalog) -> bool:
    return 0 <= time.time() - catalog.fetched_at < _CACHE_SECONDS


def _probe_image_models(provider: str, key: str) -> tuple[list[dict], int]:
    if provider == "volcengine":
        base = os.environ.get("VOLC_BASE_URL") or os.environ.get("ARK_BASE_URL") or "https://ark.cn-beijing.volces.com/api/v3"
        endpoint = f"{base.strip().rstrip('/')}/models"
        prefix = "doubao-seedream-"
    else:
        base = os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com"
        endpoint = f"{base.strip().rstrip('/')}/v1/models"
        prefix = "gpt-image-"
    try:
        request = Request(endpoint, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        with safenet.safe_urlopen(request, timeout=10) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            return [], 0
        data = json.loads(raw)
        entries = data.get("data", []) if isinstance(data, dict) else []
        if not isinstance(entries, list):
            return [], 0
        models, retired = {}, set()
        for entry in entries:
            code = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(code, str) or not _MODEL_CODE.fullmatch(code) or not code.lower().startswith(prefix):
                continue
            if is_retired_cloud_model("cloud", provider, code):
                retired.add(code.lower())
            else:
                models[code] = {"code": code, "label": code, "capability": "image"}
        return list(models.values()), len(retired)
    except (OSError, HTTPException, ValueError, TypeError, RecursionError):
        return [], 0


def sync_all_cloud_models(user_id: int | None = None, *, force: bool = False) -> dict:
    keys = {provider: _sync_key(name) for provider, name in (
        ("gemini", "GEMINI_API_KEY"), ("volcengine", "FV_KEY_VOLC"),
        ("openai", "OPENAI_API_KEY"))}
    configured = [provider for provider, key in keys.items() if key]
    models: dict[tuple[str, str, str], dict[str, str]] = {}
    provider_aliases: dict[tuple[str, str], str] = {}
    discovered = retired = 0
    for provider in configured:
        for adapter in adapters.ADAPTERS:
            if (adapter.backend == "cloud" and adapter.code == provider
                    and adapter.capability in ("image", "text")
                    and (provider == "gemini" or adapter.capability == "image")):
                provider_aliases.update({(adapter.capability, name.lower()): provider
                                         for name in (adapter.code, *adapter.aliases)})
                for spec in adapter.models:
                    if not is_retired_cloud_model("cloud", provider, spec.code):
                        models[(adapter.capability, provider, spec.code)] = {
                            "code": spec.code, "label": spec.label, "capability": adapter.capability}
        if provider == "gemini":
            result = sync_gemini_cloud_models(force=force)
            live, filtered = result["models"], result["removed_retired"]
            discovered += result["added"]
        else:
            live, filtered = _probe_image_models(provider, keys[provider])
        retired += filtered
        for model in live:
            identity = (model["capability"], provider, model["code"])
            if identity not in models and provider != "gemini":
                discovered += 1
            models.setdefault(identity, model)

    retired_keys = {key for provider in configured for key in _RETIRED_KEYS.get(provider, ())}
    try:
        registered, deleted = model_center.sync_cloud_registrations(
            {identity: model["label"] for identity, model in models.items()}, retired_keys,
            provider_aliases=provider_aliases, user_id=user_id,
        )
    except sqlite3.Error:
        raise CloudModelSyncError(503, "云端模型登记写入失败，请稍后重试") from None
    return {"added": discovered, "removed_retired": retired,
            "registered": registered, "deleted": deleted, "total": len(models),
            "source": ",".join(configured) or "no_key", "models": list(models.values())}
