"""作业成本账与生产工作台共用的币种汇总。金额在汇总完成前保持整数微单位。"""

from collections.abc import Iterable

from schemas.costs import CostBucket, CostCurrencyOut
from schemas.enums import CAPABILITIES


def currency_breakdown(rows: Iterable[dict]) -> list[CostCurrencyOut]:
    """合并仓储按币种、能力和核价状态切分的行，保留每种能力的成本明细。"""
    currencies: dict[str, CostCurrencyOut] = {}
    capabilities: dict[tuple[str, str], CostBucket] = {}
    for row in rows:
        code, cap = row["currency"], row["capability"]
        if code not in currencies:
            currencies[code] = CostCurrencyOut(
                currency=code, total_micros=0, jobs=0, known=0, pending=0, by_capability=[]
            )
        currency = currencies[code]
        if (code, cap) not in capabilities:
            item = CostBucket(
                capability=cap, capability_label=CAPABILITIES.get(cap, cap), total_micros=0, jobs=0
            )
            capabilities[code, cap] = item
            currency.by_capability.append(item)
        bucket = capabilities[code, cap]
        micros, jobs = int(row["total"] or 0), int(row["n"] or 0)
        currency.total_micros += micros
        currency.jobs += jobs
        if row["billable_status"] == "known":
            currency.known += jobs
        else:
            currency.pending += jobs
        bucket.total_micros += micros
        bucket.jobs += jobs
    return [currencies[code] for code in sorted(currencies)]
