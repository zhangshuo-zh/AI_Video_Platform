"""按需同步 Gemini 模型目录，供模型中心与适配器读取。"""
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

RETIRED_CLOUD_MODELS = {"gemini-4-argon"}
_GEMINI_PROVIDERS = {"gemini", "google-gemini", "gemini-api", "nano-banana"}
_CACHE_SECONDS = 3600
_MODEL_CODE = re.compile(r"[A-Za-z0-9._-]{1,80}")
_EXCLUDED_MARKERS = ("tts", "live", "transcribe", "computer-use", "embedding", "aqa")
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
    key, _ = secret_store.resolve("GEMINI_API_KEY")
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
    return (backend == "cloud" and provider.strip().lower() in _GEMINI_PROVIDERS
            and code.strip().lower() in RETIRED_CLOUD_MODELS)


def cached_gemini_cloud_models() -> tuple[GeminiCloudModel, ...]:
    """读取上一份成功同步的快照，刷新失败时继续使用该快照。"""
    cache = _load_snapshot(_snapshot_path())
    if cache is None:
        return ()
    try:
        _, key, identity = _credentials()
    except (sqlite3.Error, secret_store.SecretStoreUnavailable, secret_store.InvalidTag, ValueError, TypeError):
        return ()
    return cache.models if key and cache.identity == identity else ()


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


def _sync_credentials() -> tuple[str, str, str]:
    try:
        return _credentials()
    except (sqlite3.Error, secret_store.SecretStoreUnavailable, secret_store.InvalidTag, ValueError, TypeError):
        raise CloudModelSyncError(424, "GEMINI_API_KEY 无法读取，请检查供应商密钥配置") from None


def sync_gemini_cloud_models(*, force: bool = False) -> dict:
    """跨 API 进程和 Worker 发布成功快照，同一身份的并发刷新复用结果。"""
    deadline = time.monotonic() + _SYNC_SECONDS
    path = _snapshot_path()
    _, key, identity = _sync_credentials()
    if not key:
        return _summary("no_key")
    observed = _load_snapshot(path)
    if not force and observed and observed.identity == identity and _is_fresh(observed):
        return _summary("cache", observed.models, removed_retired=observed.removed_retired)

    try:
        with _sync_lock(path.with_suffix(".lock"), deadline):
            base, key, identity = _sync_credentials()
            if not key:
                return _summary("no_key")
            current = _load_snapshot(path)
            if (current and current.identity == identity and _is_fresh(current)
                    and (not force or current != observed)):
                return _summary("cache", current.models, removed_retired=current.removed_retired)
            models, retired = _fetch_models(base, key, deadline)
            _, _, current_identity = _sync_credentials()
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
    except (TimeoutError, URLError) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, TimeoutError):
            raise CloudModelSyncError(504, "同步 Gemini 模型目录超时") from None
        raise CloudModelSyncError(502, "无法连接 Gemini 模型目录") from None
    except (OSError, HTTPException, ValueError, RecursionError):
        raise CloudModelSyncError(502, "无法读取 Gemini 模型目录，请检查端点与网络") from None



def _is_fresh(catalog: _GeminiCatalog) -> bool:
    return 0 <= time.time() - catalog.fetched_at < _CACHE_SECONDS
