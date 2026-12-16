"""引擎响应统一限制实际读取量，并检查声明长度与流的结束位置。"""
from http.client import IncompleteRead


class ResponseTooLarge(ValueError):
    pass


def read_bounded(response, limit: int) -> bytes:
    data = bytearray()
    while True:
        want = min(65536, limit + 1 - len(data))
        chunk = response.read(want)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > limit:
            raise ResponseTooLarge(f"引擎响应超过 {limit} 字节上限")
    # HTTPResponse.read(size) 在 Content-Length 尚未读满时也可能直接返回 EOF。
    remaining = getattr(response, "length", None)
    if isinstance(remaining, int) and remaining > 0:
        raise IncompleteRead(b"", remaining)
    return bytes(data)
