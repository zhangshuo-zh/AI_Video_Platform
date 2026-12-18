"""执行时价只按执行时间计算。保留小数微元到各自汇总出口。"""
from decimal import Decimal, ROUND_HALF_UP


def execution_amount(hourly_micros, execution_us):
    return Decimal(hourly_micros) * execution_us / Decimal(3_600_000_000)


def rounded(amount):
    return int(Decimal(amount).to_integral_value(rounding=ROUND_HALF_UP))
