"""动作模板按镜头意图选择。原始素材仅在项目内回看，不作为视频模型的骨骼输入。"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Cue:
    code: str
    title: str
    framing: str
    beats: tuple[str, ...]
    positive: str
    negative: str
    inspect: str


CATALOG = (
    Cue("walk", "自然行走", "全身", ("前脚接地", "重心越过支撑脚", "后脚蹬离"),
        "Short low steps on separate tracks, the weight rolls over each foot before the opposite heel lifts. Arms swing loosely in counterpoint.",
        "high kick, runway walk, crossed legs, sliding feet, floating feet, marching",
        "核对脚跟接触和前后脚承重。侧向素材只参照节奏，不推断正面步宽。"),
    Cue("stop", "减速停步", "全身", ("末步缩短", "后脚跟上", "双脚承重", "衣摆回落"),
        "Short low steps decelerate. The last heel touches down close to the ground and the trailing foot draws alongside. Both feet stay planted for the last beat. The hem swings once and settles.",
        "high kick, runway walk, crossed legs, sliding feet, floating feet, marching, extra steps, stumbling",
        "先看承重脚，再看衣摆。尾帧应站稳。避免用背手转身片段驱动摆臂。"),
    Cue("look", "察觉转头", "半身", ("目光先移", "头部跟随", "肩膀微动"),
        "The eyes shift first. The head follows in one small smooth turn, the shoulders barely follow. Hold the new eyeline.",
        "spinning, abrupt head snap, turning completely away, wandering gaze",
        "核对视线方向、转头幅度和肩线。"),
    Cue("take", "解扣取物", "手部近景", ("手指贴合", "握紧解扣", "带离腰间", "翻腕托稳"),
        "The fingertips touch the rim first. Thumb and fingers close around opposite edges before the clasp releases. The wrist lifts the same single object from its attachment. The sleeve follows. The empty fastening stays visible as the palm turns up to support its weight.",
        "extra fingers, fused fingers, duplicate object, object sliding through hand, floating object, disappearing wrist, rubber hand",
        "确认指腹遮住边缘后道具才移动，原挂点不能再留一个副本。"),
    Cue("hold", "握持托举", "手部近景", ("手掌承重", "手腕带动", "袖口跟随"),
        "The fingers support the same object throughout. The wrist leads the motion, the object keeps its thickness and the cuff follows with a slight delay.",
        "extra fingers, fused fingers, floating object, duplicate prop, warped edges",
        "先后核对抓握遮挡、厚度、腕部转动。"),
    Cue("dial", "盘面异动", "道具特写", ("盘体稳定", "指针转动", "阵纹回应"),
        "The hand stays steady. The fine needle pivots around the fixed center while the engraved rim stays rigid. Reflections change gently over the metal.",
        "spinning entire dial, multiple needles, melting metal, extra hands, flicker",
        "核对轴心、刻度和转动方向，发光不能盖住手指。"),
    Cue("react", "抬眼反应", "面部特写", ("凝视", "瞳孔上移", "神情收住"),
        "The gaze lifts subtly, then steadies. A small breath softens the cheeks. Loose strands respond gently to the air.",
        "exaggerated expression, identity change, wandering eyes, lip chatter",
        "核对视线落点、眼睑和发际线。"),
    Cue("draw", "拔剑出鞘", "腰部近景", ("手掌握柄", "剑身沿鞘滑出", "剑尖离鞘", "稳住剑身"),
        "The fingers close around the hilt. The other hand steadies the scabbard. The blade slides out along its axis and stops clear of the sheath.",
        "extra sword, blade through hand, bending blade, moving scabbard, reversed grip",
        "确认剑柄在握持手，另一手固定剑鞘，剑身与鞘口对齐。"),
    Cue("fight", "交锋收势", "双人中景", ("交代方位", "接触", "受力收势"),
        "Keep the fighters distinct on their respective sides. One readable exchange, contact, recoil and a balanced recovery.",
        "intersecting bodies, duplicate weapon, switching sides, extra limbs",
        "交锋前后人物和兵器归属不换位，复杂招式分镜处理。"),
    Cue("speech", "单人对白", "近景", ("吸气", "说话", "停顿"),
        "The speaker articulates the given line once, with restrained head movement and a natural pause at the end.",
        "extra speaker, facial distortion, subtitles",
        "只使用本镜台词，已有对白音轨时核对是否重复。"),
)
BY_CODE = {cue.code: cue for cue in CATALOG}
STOP = r"停步|站定|停下|停稳|止步|驻足|停住|停止行走|\bstop(?:s|ped|ping)?\b|standstill"
WALK = r"走来|走向|走过|迈步|行走|走近|走到|前行|步行|漫步|步伐|走了几步|\b(?:walk\w*|footstep\w*)\b"
LOOK = r"回眸|转头|望向|转向|察觉|看向|扭头|转过头|\b(?:looks? (?:up|towards?)|turns? (?:her|his|their) head)\b"
DRAW = r"拔剑|抽剑|剑出鞘|拔出(?:长|宝)?剑|\bdraws? (?:a |the |her |his )?sword\b"
TAKE = r"取下|解下|解扣|摘下|取出|\b(?:unclips?|unhooks?|unfastens?|detach(?:es)?)\b"
DIAL = r"指针|盘面(?:亮起|发光|异动)|\b(?:pointer|needle)\b"
HOLD = r"抓握|托起|握住|翻转|伸手|手指|手腕|握剑|\b(?:wrist|grip|fingers?|holds?|holding|lifts? the)\b"
REACT = r"抬眼|抬眸|眼神变化|眼中闪过|睁大眼|\b(?:raises?|lifts?) (?:her|his|their) (?:gaze|eyes)\b"
FIXED = r"固定(?:机位|镜头|摄影机)|机位固定|静止机位|locked tripod|fixed camera|static (?:shot|camera)"
MOVE = r"跟拍|跟随镜头|推镜|拉镜|推近|拉远|运镜向|镜头平移|摇镜|手持摄影|\b(?:tracking shot|dolly|handheld|zoom|panning)\b"


def detect(text, *, action=False, pair=False, dialogue=False):
    """一镜只推荐一组主动作，复合意图给出拆镜顺序。"""
    actions = "|".join((DRAW, TAKE, HOLD, DIAL, STOP, WALK, REACT, LOOK))
    text = re.sub(r"(?:不要|禁止|避免|没有|不再|不得|不|勿|并未|\bno |\bwithout |\bdo not )"
                  rf"(?:再|完整)?(?:{actions})", "", text.lower())
    codes = []
    if re.search(STOP, text):
        codes.append("stop")
    elif re.search(WALK, text):
        codes.append("walk")
    if re.search(REACT, text):
        codes.append("react")
    elif re.search(LOOK, text):
        codes.append("look")
    if re.search(DRAW, text):
        codes.append("draw")
    elif re.search(TAKE, text):
        codes.append("take")
    elif re.search(HOLD, text) and not re.search(DIAL, text):
        codes.append("hold")
    if re.search(DIAL, text):
        codes.append("dial")
    if action and pair:
        codes.insert(0, "fight")
    if dialogue:
        codes.append("speech")
    # 拆镜参考沿用动作第一次出现的顺序，避免让“取盘后抬眼”变成“抬眼后取盘”。
    patterns = dict(stop=STOP, walk=WALK, look=LOOK, react=REACT, take=TAKE, hold=HOLD, dial=DIAL, draw=DRAW)

    def position(code):
        match = re.search(patterns[code], text) if code in patterns else None
        return match.start() if match else (-1 if code == "fight" else len(text))

    return sorted(codes, key=position)


def camera(text, setting=""):
    movement = str(setting or "").strip().lower()
    if movement and movement not in ("无", "默认", "未指定"):
        return "fixed" if movement == "固定" or re.search(FIXED, movement) else "free"
    if re.search(MOVE, text):
        return "free"
    return "fixed" if re.search(FIXED, text) else "unspecified"


def combine_negative(original, extra):
    seen: set[str] = set()
    result = []
    for word in re.split(r"[,，]", (original or "")+","+extra):
        word = word.strip()
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            result.append(word)
    return ", ".join(result)


def compose(code, ltx, camera_mode, original="", *, dialogue=False):
    cue = BY_CODE[code]
    positive = cue.positive
    negatives = cue.negative
    if camera_mode == "fixed":
        positive += " Locked tripod. The background landmarks stay fixed in frame."
        negatives += ", camera shake, pan, zoom, tracking shot"
    if code in ("walk", "stop"):
        positive += " Both feet and the entire figure remain visible."
    if not dialogue and code in ("look", "react"):
        positive += " Lips remain relaxed and closed."
    if not ltx:
        negatives += ", abrupt cuts, text, watermark"
    return dict(positive=positive, negative="" if ltx else combine_negative(original, negatives))


def options(ltx, camera_mode, original, dialogue):
    for cue in CATALOG:
        if cue.code == "speech" and not dialogue:
            continue
        yield {**asdict(cue), **compose(cue.code, ltx, camera_mode, original, dialogue=dialogue)}
