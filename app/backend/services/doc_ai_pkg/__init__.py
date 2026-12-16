"""文档 AI 兼容导出。实现放在各业务模块。"""

from .routing import (
    adapt_text_params,
    _text_health_row,
    _explicit_text_route,
    text_ai_route,
    list_text_ai_models,
)
from .pricing import text_route_pricing, resolve_text_job_cost
from .context import (
    _ai_input,
    CONTEXT_ASSETS_MAX_CHARS,
    CONTEXT_REF_DOC_MAX_CHARS,
    CONTEXT_TOTAL_MAX_CHARS,
    CONTEXT_MAX_REF_DOCS,
    _bounded_lines,
    _asset_line,
    _affix_line,
    _ordered_visible_assets,
    _OptionAssets,
    build_doc_ai_context,
)
from .options import (
    doc_ai_options,
    _project_draft_doc,
    project_draft_options,
    project_summary_options,
)
from .submission import (
    _Submission, _identity, _create_text_job,
    submit_project_draft_job,
    submit_project_summary_job,
    submit_doc_ai_job,
)
from .preview import (
    _project_draft_preview_base,
    project_draft_preview,
    project_summary_preview,
    _ai_ref,
    _ai_job_for_doc,
    _ai_result_text,
    doc_ai_job_view,
    doc_ai_preview,
)
from .apply import apply_doc_ai
import adapters
import docai
import jobfiles
import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from config import DOC_MAX_BYTES, LOCK_MINUTES
from models import ASSET_KINDS, JOB_STATUSES, JobEstimateIn
from repositories.content import assets, episodes, shots
from repositories.documents import documents
from repositories.knowledge import knowledge
from repositories.jobs import jobs as job_repo
from repositories.providers import providers as provider_repo
from types import SimpleNamespace
from workspace import PathError
from ..documents import create_document, read_content, save_content
from ..errors import Conflict, DocAiJobMissing, NoRoute
from ..jobs import _cost_of, shot_asset_ids
from ..knowledge import _json_list
from ..providers import resolve_provider

__all__ = [
    "adapt_text_params",
    "text_route_pricing",
    "resolve_text_job_cost",
    "_text_health_row",
    "_explicit_text_route",
    "text_ai_route",
    "list_text_ai_models",
    "_ai_input",
    "CONTEXT_ASSETS_MAX_CHARS",
    "CONTEXT_REF_DOC_MAX_CHARS",
    "CONTEXT_TOTAL_MAX_CHARS",
    "CONTEXT_MAX_REF_DOCS",
    "_bounded_lines",
    "_asset_line",
    "_affix_line",
    "_ordered_visible_assets",
    "_OptionAssets",
    "build_doc_ai_context",
    "doc_ai_options",
    "_project_draft_doc",
    "project_draft_options",
    "_Submission", "_identity", "_create_text_job",
    "submit_project_draft_job",
    "_project_draft_preview_base",
    "project_draft_preview",
    "project_summary_options",
    "submit_project_summary_job",
    "project_summary_preview",
    "submit_doc_ai_job",
    "_ai_ref",
    "_ai_job_for_doc",
    "_ai_result_text",
    "doc_ai_job_view",
    "doc_ai_preview",
    "apply_doc_ai",
    "adapters",
    "docai",
    "jobfiles",
    "json",
    "sqlite3",
    "Iterable",
    "dataclass",
    "DOC_MAX_BYTES",
    "LOCK_MINUTES",
    "ASSET_KINDS",
    "JOB_STATUSES",
    "JobEstimateIn",
    "assets",
    "episodes",
    "shots",
    "documents",
    "knowledge",
    "job_repo",
    "provider_repo",
    "SimpleNamespace",
    "PathError",
    "create_document",
    "read_content",
    "save_content",
    "Conflict",
    "DocAiJobMissing",
    "NoRoute",
    "_cost_of",
    "shot_asset_ids",
    "_json_list",
    "resolve_provider",
]
