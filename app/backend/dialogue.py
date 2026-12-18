"""分镜、批量配音和巡检使用同一套说话人识别规则。"""
import re

_PREFIX = re.compile(r'^\s*([^\s：:]{1,80})[：:]\s*[「“"]?(.+?)[」”"]?\s*$')
_DIRECTION = re.compile(r"[（(][^（）()]*[)）]$")
_QUOTE = re.compile(r'[「“"]([^」”"]{2,200})[」”"]')


def dialogue_line(text: str, names: dict, speakers: list[str], *,
                  explicit: bool = False) -> tuple[str, str] | None:
    """结构化台词无需再加引号。多人同镜且没有称谓时不擅自指定说话人。"""
    text = text.strip()
    if not text:
        return None
    m = _PREFIX.match(text)
    if m:
        speaker = m[1]
        if speaker.lower() not in names:
            speaker = _DIRECTION.sub("", speaker).strip()
        if explicit or speaker.lower() in names or _QUOTE.search(text):
            return speaker, m[2].strip()
    speaker = speakers[0] if len(speakers) == 1 else ""
    quoted = _QUOTE.fullmatch(text) if explicit else _QUOTE.search(text)
    if quoted:
        return speaker, quoted[1].strip()
    return (speaker, text) if explicit else None
