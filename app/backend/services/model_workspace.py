"""模型选型只读快照。只复用本机信息、实例登记和本项目回执，不探活，不读取产物。"""
import platform

from production_pkg.stats import _machine_total_gb
from repositories import model_samples
from repositories.engine_instances import engine_instances, engine_probe_log
from services.hardware_fit import GIB, memory_risk
from services.production_pkg.metering import execution_amount, rounded
from shot_generation import measurements


def _devices() -> list[dict]:
    logs = engine_probe_log.latest_by_instance()
    nodes = []
    for row in engine_instances.instances():
        node = {key: row[key] for key in (
            "id", "engine_code", "display_name", "connection_type", "cloud_provider",
            "gpu_name", "vram_gb", "hourly_price_micros", "currency", "enabled")}
        probe = logs.get(row["id"])
        node.update(last_probe_at=probe["created_at"] if probe else None,
                    last_probe_state=probe["state"] if probe else None)
        nodes.append(node)
    return nodes


def _sample(row, devices) -> dict:
    fields = ("id", "capability", "execution_mode", "provider_code", "model_code", "engine_instance_id",
              "elapsed_ms", "actual_cost_micros", "cost_micros", "currency", "finished_at")
    result = {key: row[key] for key in fields}
    meter = measurements(row["resources_json"])
    gpu = meter["gpu"] or {}
    peak = gpu.get("peak_bytes")
    node = devices.get(row["engine_instance_id"])
    name = meter["gpu_name"] or gpu.get("device") or ""
    capacity, changed = None, False
    if node and node["engine_code"] == row["provider_code"]:
        gpu_name = node["gpu_name"].strip().casefold()
        changed = bool(gpu_name and meter["gpu_name"] and gpu_name != meter["gpu_name"].strip().casefold())
        if node["vram_gb"] and not changed:
            capacity = node["vram_gb"] * GIB
    rate, ms = meter["hourly_micros"], meter["execution_ms"]
    rental = rounded(execution_amount(rate, ms * 1000)) if rate and ms and meter["currency"] else None
    return dict(result, execution_ms=ms, peak_bytes=peak, gpu_name=name,
                gpu_changed=changed, total_bytes=gpu.get("total_bytes"),
                memory_risk=memory_risk(peak, capacity), rental_micros=rental,
                rental_currency=meter["currency"] if rental is not None else "")


def model_workspace_snapshot(project_id: int | None) -> dict:
    nodes = _devices()
    devices = {node["id"]: node for node in nodes}
    samples = [] if project_id is None else [_sample(r, devices) for r in model_samples.successes(project_id)]
    host = dict(os=platform.system(), arch=platform.machine(), memory_gib=_machine_total_gb() or None)
    return dict(host=host, nodes=nodes, samples=samples, project_id=project_id)
