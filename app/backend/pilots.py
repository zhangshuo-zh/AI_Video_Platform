"""可独立关闭的试点。接口按同一份配置判断，关闭入口不影响已有任务和档案。"""
from config import _env_bool

_KEYS = ("scene_refs", "review_issues", "generation_steps", "foley_v2")


def enabled(key: str) -> bool:
    return key in _KEYS and _env_bool(f"FASTVIDEO_PILOT_{key.upper()}", True)


def switches() -> dict[str, bool]:
    """随登录态下发，客户端无需为各个模块分别探测。"""
    return {key: enabled(key) for key in _KEYS}
