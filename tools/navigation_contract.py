"""浏览器验收共用的管理员导航预期，独立于前端模块注册表。"""
from collections import Counter
from collections.abc import Iterable

PRIMARY_LABELS = (
    "模块地图", "项目工作台", "项目中心", "创作中心", "资产中心", "设定中心",
    "生成中心", "产线中心", "音频中心", "审核中心", "成片中心", "交付中心",
    "模型中心", "智能体中心", "平台监控", "系统设置",
)


def check_primary_navigation(labels: Iterable[str] | None) -> tuple[bool, str]:
    """只核对每项是否恰好出现一次。分组和排序由各页面单独验收。"""
    current = Counter(labels or ())
    wanted = Counter(PRIMARY_LABELS)
    missing = list((wanted - current).elements())
    extra = list((current - wanted).elements())
    return current == wanted, f"共 {sum(current.values())} 项，缺少 {missing}，意外或重复 {extra}"


def check_module_routes(modules: list[dict]) -> None:
    """镜头工作台只允许从深链进入，排版检查仍需覆盖它。"""
    ok, detail = check_primary_navigation(m["label"] for m in modules if not m.get("hidden"))
    assert ok, detail
    hidden = [m["id"] for m in modules if m.get("hidden")]
    assert hidden == ["shot"], ("隐藏路由", hidden)
    ids = [m["id"] for m in modules]
    assert all(ids) and len(set(ids)) == len(ids), ("缺失或重复的路由 ID", ids)
