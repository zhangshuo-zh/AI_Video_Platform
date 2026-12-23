"""生成前评估与模型对照共用同一显存余量标准。"""
GIB = 1024 ** 3


def memory_risk(peak, capacity):
    if not peak or not capacity:
        return "unknown"
    if peak > capacity:
        return "over"
    if capacity - peak < max(GIB, capacity // 10):
        return "tight"
    return "room"
