"""Draft structured asset concepts using configured text models."""
from __future__ import annotations

from contextvars import ContextVar
import json
import os
import re
import secrets
import time
from threading import BoundedSemaphore, Lock
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidTag

import chatgpt_plan
import chatgpt_usage
import cloud_run
import engine_launch
import secret_store
from repositories.content import assets
from repositories.engine_instances import engine_instances
from repositories.model_center import model_center
from repositories.providers import providers as provider_repo
from schemas.assets import (
    AssetRandomCharacterIn,
    AssetRandomCharacterOut,
    AssetRefinePromptIn,
    AssetRefinePromptOut,
    AssetRerollAttrIn,
    AssetRerollAttrOut,
    AssetTranslatePromptIn,
    AssetTranslatePromptOut,
)
from schemas.content import clean_appearance_attrs
from schemas.enums import ASSET_KINDS, AssetKind

from .asset_vision_transport import _VisionError, _request
from .content_operations import ContentOperationError

_MAX_REQUESTS = BoundedSemaphore(4)
_OLLAMA_LAUNCH_LOCK = Lock()
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOW_AUTO_START: ContextVar[bool] = ContextVar("asset_random_allow_auto_start", default=False)
_OLLAMA_STARTED: ContextVar[bool] = ContextVar("asset_random_ollama_started", default=False)
_TOTAL_SECONDS = 110.0
_DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
_DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
_CREDENTIAL = re.compile(r"\b(?:authorization\s*[:=]|bearer\s+|sk-[a-z0-9_-]{12,})", re.I)

# 每组依次抽取世界观场景、角色身份与视觉特征。
_GENRE_SEEDS = {
    "xianxia": (
        ("云海剑宗", "灵脉秘境", "山门药谷", "古仙洞府"),
        ("清冷剑修", "游历丹师", "落魄阵法师", "失忆剑灵"),
        ("青玉发冠与交领道袍", "流苏玉佩与束袖", "随身丹炉与绣云腰封", "古剑匣与玄色道袍"),
    ),
    "guofeng_wuxia": (
        ("江南水寨", "边关驿站", "宫廷内苑", "山城武馆"),
        ("寡言镖师", "隐姓剑客", "机敏女官", "沉稳捕快"),
        ("竹纹发簪与短披风", "革带与束袖劲装", "织锦汉服与银钗", "皂靴与皮质护腕"),
    ),
    "anime_fantasy": (
        ("浮岛魔法学院", "异世界港城", "森林精灵王国", "日式妖怪街"),
        ("困倦召唤师", "冒失的骑士学徒", "外冷内热的元素法师", "旅行魔药师"),
        ("缎带领结与学院斗篷", "星纹魔杖与短靴", "水晶胸针与奇幻礼装", "褶边袖口与护符袋"),
    ),
    "urban_romance": (
        ("雨夜都市", "写字楼商圈", "老街公寓", "深夜咖啡店"),
        ("克制的律师", "敏锐的调查记者", "随和的建筑师", "独来独往的编辑"),
        ("长风衣与细框眼镜", "利落西装与金属腕表", "针织衫与通勤包", "牛仔外套与银质耳钉"),
    ),
    "cyberpunk": (
        ("霓虹地下街", "轨道空间站", "全息数据城", "义体改装工坊"),
        ("冷静的义体技师", "叛逆的数据潜行者", "失业的仿生警探", "寡言的星舰领航员"),
        ("荧光缝线机能服与露指手套", "碳纤维义肢与模块腰带", "目镜与合金耳饰", "夜光接口与高领机能夹克"),
    ),
    "apocalypse": (
        ("风蚀废土", "废弃水库", "沙暴前哨", "迁徙车队"),
        ("谨慎的物资搜寻员", "沉默的游医", "机警的巡路员", "稳重的车队技师"),
        ("磨损护膝与防尘围巾", "帆布战术背心与水壶", "补缀护肩与工具包", "滤尘面罩与旧皮手套"),
    ),
    "western_fantasy": (
        ("北境石堡", "维多利亚齿轮城", "山地炼金工坊", "雾港飞艇码头"),
        ("守信的游侠", "顽固的钟表匠", "古怪的炼金学徒", "敏锐的飞艇领航员"),
        ("雕花皮甲与斗篷扣", "齿轮怀表与呢料马甲", "铜框护目镜与皮手套", "束腰长外套与铜饰腰带"),
    ),
    "cute_comedy": (
        ("社区烘焙坊", "公寓屋顶菜园", "街角杂货店", "放学后的社团教室"),
        ("冒失的烘焙学徒", "较真的小园丁", "爱讲冷笑话的店员", "害羞的手工社成员"),
        ("圆领毛衣与动物发夹", "口袋围裙与果冻色发绳", "软绒开衫与圆框眼镜", "彩色背带裤与毛毡徽章"),
    ),
}

_GENRE_GUIDANCE = {
    "xianxia": (
        "东方仙侠/玄幻修真。采用东亚清雅美型骨相、清晰柔和的面部轮廓与含蓄眉眼；"
        "服饰与配饰可用道袍、发冠、玉佩、法宝，禁止现代西装或赛博夹克。"
    ),
    "guofeng_wuxia": (
        "国风武侠/宫廷古韵。采用东亚骨相与清俊眉眼，服饰与配饰可用汉服、江湖劲装、发簪、披风。"
    ),
    "anime_fantasy": (
        "日系奇幻/异世界。采用精致日系轮廓与富有表现力的眉眼，服饰可用学院制服或分层的奇幻礼装。"
    ),
    "urban_romance": (
        "现代都市/悬疑日常。采用东亚都市美型骨相与自然眉眼，服饰可用风衣、西装或其他现代通勤服。"
    ),
    "cyberpunk": (
        "赛博朋克/未来科幻。突出锐利的面部轮廓，服饰与配饰可用机能服、机械义体和带霓虹冷光的接口。"
    ),
    "apocalypse": (
        "末世废土/生存冒险。采用经风霜磨砺的鲜明骨相，服饰与配饰可用战术装备、做旧护具和补缀织物。"
    ),
    "western_fantasy": (
        "欧美奇幻/蒸汽朋克。采用立体欧美骨相与深邃眉眼，服饰与配饰可用皮甲、维多利亚剪裁和黄铜齿轮。"
    ),
    "cute_comedy": (
        "萌系日常/治愈搞笑。采用圆润亲和的脸型，允许偏Q萌大眼比例，搭配柔软的日常服装和趣味小配饰。"
    ),
}


_ART_STYLE_GUIDANCE = {
    "2d": (
        "本项目全局画风锁定为【2D 日漫赛璐璐】：使用清晰线稿、赛璐璐平涂或细腻动漫插画风格；"
        "严禁出现 3D渲染、Unreal Engine、Blender、Octane render、PBR材质、次表面散射、写实摄影等 3D/真人词。"
    ),
    "25d": (
        "本项目全局画风锁定为【2.5D 半写实厚涂】：使用立体明暗过渡、丰富材质笔触的 2.5D 半写实厚涂立绘风格；"
        "严禁出现 cel-shaded、flat colors、crisp lineart、2D平涂、赛璐璐、黑色描边线稿 等纯 2D 词。"
    ),
    "3d": (
        "本项目全局画风锁定为【3D 国漫 CG 渲染】：采用电影级 UE5 / Octane 3D 写实向 CG 渲染，"
        "使用细腻皮肤与服装材质、次表面散射与体积光影，完全无线稿；"
        "严禁出现 cel-shaded、flat colors、lineart、2D、赛璐璐、平涂、线稿。"
    ),
}


APPEARANCE_ATTR_SPECS: tuple[tuple[str, str, str], ...] = (
    ("vibe_render", "画风质感与体态", "符合本项目画风的质感与气质，如：电影级 UE5 写实向 3D 国漫 CG 渲染，清冷克制"),
    ("body_age", "年龄段与体型", "年龄段、头身比例与体型，如：成年女性，约 7.5 头身清瘦修长"),
    ("face_shape", "脸型与骨相", "骨相与面部轮廓，如：东亚清雅美型骨相，鹅蛋脸，下颌线清晰收敛"),
    ("eyes_makeup", "眉眼与眼妆", "眉眼轮廓、瞳色与眼妆，如：眼型狭长微垂，淡霜灰蓝瞳，眼尾淡绯晕染"),
    ("hair_style", "发型与发色", "发色、长度与发型细节，如：银灰近白长发，中分垂顺及腰，额前碎发微散"),
    ("hair_accessory", "发饰与头饰", "发冠、发簪或头饰，若无特色发饰可简写无发饰，如：头顶素银小莲冠，白绢松系"),
    ("outfit", "主服饰与材质", "全身服装层次、配色与材质，如：月白窄袖道袍，外罩半透霜青长披，束绣云腰封"),
    ("accessories", "随身配饰与器物", "腰饰、佩剑或手持器物，如：左腰青铜小丹炉，右腰素鞘长剑"),
)
SCENE_ATTR_SPECS: tuple[tuple[str, str, str], ...] = (
    ("vibe_render", "画风质感与氛围", "符合项目画风的渲染质感与环境氛围，如：赛璐璐线稿，幽静而空旷"),
    ("space_layout", "空间结构与构图", "空间层次、动线与相对位置，如：石阶从前景通向中庭，回廊沿两侧延伸"),
    ("architecture", "建筑风格与时期", "时代特征与建筑形制，自然场景可写地貌，如：明代木构院落，歇山顶与斗拱"),
    ("lighting_weather", "光照与天气时段", "时段、天气、光源和光影方向，如：薄雾清晨，东侧斜光穿过回廊"),
    ("palette_material", "主色调与材质", "环境主色和建筑或地表材质，如：灰青石板与栗色木梁，铜件带锈绿"),
    ("focal_landmarks", "核心地标与陈设", "可辨识的地标、陈设及位置，如：中庭中央立一口青铜钟，左侧摆两只石灯"),
)
PROP_ATTR_SPECS: tuple[tuple[str, str, str], ...] = (
    ("vibe_render", "画风质感与风格", "符合项目画风的渲染质感与造型风格，如：半写实厚涂，复古机械风"),
    ("shape_scale", "造型轮廓与尺寸比例", "整体轮廓、部位比例与尺寸参照，如：掌心大小的扁圆表壳，短柄约占全长三分之一"),
    ("material_craft", "主体材质与工艺", "主体材质、制作与连接工艺，如：冲压黄铜外壳，玻璃镜面嵌入铜框"),
    ("color_finish", "配色与表面质感", "主辅配色及表面处理，如：暗金配墨绿，主体拉丝，边缘抛光"),
    ("wear_detail", "岁月痕迹与特殊纹样", "磨损、刻痕和辨识纹样，如：边缘有细划痕，背面蚀刻三圈同心纹"),
    ("functional_parts", "结构细节与部件", "可见部件及其位置、连接关系，如：顶部有滚花旋钮，右侧铰链连接翻盖"),
)
ATTR_SPECS_BY_KIND = {
    "character": APPEARANCE_ATTR_SPECS,
    "scene": SCENE_ATTR_SPECS,
    "prop": PROP_ATTR_SPECS,
}
_CONSISTENCY_SUFFIX = {
    "character": "正面、侧面、背面比例一致。",
    "scene": "不同镜头下空间布局、光照与核心地标保持一致。",
    "prop": "不同视角下道具比例、材质与部件位置保持一致。",
}
_PROP_SEEDS = {
    "xianxia": ("引灵罗盘", "封灵玉匣"),
    "guofeng_wuxia": ("竹制令牌", "雕花酒壶"),
    "anime_fantasy": ("星纹魔杖", "旅行药瓶"),
    "urban_romance": ("旧胶片相机", "通勤腕表"),
    "cyberpunk": ("全息记录仪", "便携数据终端"),
    "apocalypse": ("修补过的水壶", "手摇收音机"),
    "western_fantasy": ("齿轮怀表", "炼金量杯"),
    "cute_comedy": ("动物造型计时器", "果冻色浇水壶"),
}
_CONCEPT_GUIDANCE = {
    "scene": "主体为环境，描述空间层次、相对位置、时代与地貌、光源和地标，避免人物或一次性事件。",
    "prop": "主体为单个道具，描述可辨识的轮廓、尺寸参照、材质和部件关系，避免持有者、动作和背景。",
}

_IMAGE_PROMPT_DETAILS = {
    "character": (
        "交代年龄段与头身比例、符合题材的脸型骨相、眉眼轮廓与瞳色，再写发色、长度、分缝与发冠发饰。"
        "说明内外层服装各自的剪裁与布料材质，以及随身配饰固定在角色自身左侧或右侧的具体位置。"
        "只描述稳定外观，省略背景与一次性动作。"
    ),
    "scene": (
        "串联前景、中景与远景，让道路、河流或视线动线通向核心地标，交代地标与周边景物的相对位置。"
        "写明建筑形制与时代（自然环境写地貌），将石、木、金属或植被的表面肌理落实到具体位置。"
        "结合天气与时段说明主光源方向、投影和色温。只用正向空境表述，如描写静谧庭院中延伸的石阶，"
        "严禁在正文中列出否定人物词。"
    ),
    "prop": (
        "以孤立静物展示构图呈现单件道具，先写整体轮廓、尺寸参照与部位比例，再写主辅材质及其工艺，"
        "如合金边框上的刻纹、铜面包浆或漆面。将配色、表面光洁度与磨损刻痕对应到具体部位，"
        "说明功能部件的连接位置关系。只用正向表述，严禁在正文中列出否定人物或手部的词语。"
    ),
}


def _image_prompt_guidance(kind: AssetKind) -> str:
    return (
        "面向 FLUX/SDXL、Flux-Klein 与 Qwen-Image-2.1，目标为 80-180 词。"
        "使用英文逗号分隔的完整自然语言描述短语，每个短语写清主体与其属性或位置关系，避免堆砌单词标签。"
        + _IMAGE_PROMPT_DETAILS[kind]
    )


def compose_consistency_prompt(attrs: dict[str, str], kind: AssetKind = "character") -> str:
    """按该资产类型的字段顺序将视觉属性拼装为一致性提示词。"""
    cleaned = clean_appearance_attrs(attrs, kind)
    if not cleaned:
        return ""
    return "；".join(cleaned.values()) + "；" + _CONSISTENCY_SUFFIX[kind]


def _asset_style_rule(art_style: str, kind: AssetKind) -> str:
    style_rule = _ART_STYLE_GUIDANCE.get(art_style, _ART_STYLE_GUIDANCE["2d"])
    if kind == "character":
        return style_rule
    return style_rule.replace("厚涂立绘", "厚涂").replace(
        "细腻皮肤与服装材质、次表面散射与体积光影", "细腻的表面材质与体积光影",
    )


def _concept_seed_hint(theme: str, existing_names: list[str], art_style: str,
                       genre_style: str, style_notes: str, kind: AssetKind) -> str:
    label = ASSET_KINDS[kind]
    specs = ATTR_SPECS_BY_KIND[kind]
    base = theme
    if not base:
        base = secrets.choice(_GENRE_SEEDS[genre_style][0])
        if kind == "prop":
            base += f" · {secrets.choice(_PROP_SEEDS[genre_style])}"
    notes = style_notes.strip()
    notes_line = f"项目风格备注：{notes}\n" if notes else ""
    avoid_line = f"\n避免与已有{label}重名：{'、'.join(existing_names[:20])}" if existing_names else ""
    attr_lines = "\n".join(f'  - "{key}": {name}（{hint}）' for key, name, hint in specs)
    return (
        f"你是一位专业动漫{label}设定师。请根据灵感随机创作一个原创{label}，只输出严格 JSON 对象，不要输出任何额外说明或 Markdown。\n"
        f"{_asset_style_rule(art_style, kind)}\n"
        f"本项目题材锁定为【{genre_style}】。{label}须符合该题材的世界观和时代。{_CONCEPT_GUIDANCE[kind]}\n"
        "用灵感词确定主题，用风格备注细化中英文生图提示词，发生冲突时以项目题材与画风为准。\n"
        f"{notes_line}"
        "JSON 字段要求：\n"
        '- "name": 简短好记的资产名（2-12 字）\n'
        f'- "summary": 一两句话概括{label}设定与用途（40-180 字）\n'
        '- "tags": 3-5 个符合项目题材的简短标签数组（每个 2-6 字）\n'
        '- "aliases": 1-2 个简称数组\n'
        f'- "appearance_attrs": 包含以下 {len(specs)} 项中文视觉属性（每项 6-45 字）：\n'
        f"{attr_lines}\n"
        '- "consistency_prompt": 用于跨镜头绘图的中文一致性提示词，按顺序串联上述视觉属性，'
        f'并明确“{_CONSISTENCY_SUFFIX[kind]}”\n'
        f'- "image_prompt_en": 与 consistency_prompt 对应的纯英文生图提示词，遵守项目画风与题材。{_image_prompt_guidance(kind)}\n'
        f"创作灵感种子：{base}{avoid_line}"
    )


def _seed_hint(theme: str, existing_names: list[str], art_style: str = "2d",
               genre_style: str = "anime_fantasy", style_notes: str = "",
               kind: AssetKind = "character") -> str:
    if genre_style not in _GENRE_SEEDS:
        genre_style = "anime_fantasy"
    clean = theme.strip()
    if kind != "character":
        return _concept_seed_hint(clean, existing_names, art_style, genre_style, style_notes, kind)
    base = clean or " · ".join(secrets.choice(pool) for pool in _GENRE_SEEDS[genre_style])
    has_explicit_gender = bool(re.search(
        r"(男|女|少女|少男|少年|师妹|师姐|师兄|师弟|姑娘|公子|大叔|御姐|萝莉|正太|1girl|1boy|\bfemale\b|\bmale\b|\bwoman\b|\bman\b|\bgirl\b|\bboy\b)",
        clean,
        re.I,
    ))
    gender_line = ""
    if not has_explicit_gender:
        picked_gender = secrets.choice(("女性", "男性"))
        gender_line = f"本次随机性别锁定为【{picked_gender}】，姓名、体态特征、面容、发饰与服饰必须完全契合{picked_gender}设定。\n"
    avoid = "、".join(existing_names[:20])
    avoid_line = f"\n避免与已有角色重名：{avoid}" if avoid else ""
    style_rule = _ART_STYLE_GUIDANCE.get(art_style, _ART_STYLE_GUIDANCE["2d"])
    notes = style_notes.strip()
    notes_line = f"项目风格备注：{notes}\n" if notes else ""
    proportions = (
        "头身比例可采用圆润的Q萌比例，保留项目画风要求的材质和渲染。"
        if genre_style == "cute_comedy"
        else "默认使用成年写实头身比例（7–7.5 头身），少年或幼年角色采用符合年龄的比例。"
    )
    attr_lines = "\n".join(
        f'  - "{key}": {label}（{hint}）' for key, label, hint in APPEARANCE_ATTR_SPECS
    )
    return (
        "你是一位专业动漫角色设定师。请根据灵感随机创作一位辨识度极高的原创角色，只输出严格 JSON 对象，不要输出任何额外说明或 Markdown。\n"
        f"{style_rule}\n"
        f"本项目题材锁定为【{genre_style}】：{_GENRE_GUIDANCE[genre_style]}\n"
        "世界观、姓名、脸型骨相与五官、服饰、配饰和标签必须符合项目题材。"
        "用灵感词确定角色主题，用风格备注细化中英文生图提示词，发生冲突时以项目题材与画风为准。\n"
        f"{proportions}\n"
        f"{gender_line}"
        f"{notes_line}"
        "JSON 字段要求：\n"
        '- "name": 简短好记的角色名（2-12 字）\n'
        '- "summary": 一两句话概括性格、身份与故事感（40-180 字）\n'
        '- "tags": 3-5 个符合项目题材的简短标签数组（每个 2-6 字）\n'
        '- "aliases": 1-2 个外号或简称数组\n'
        '- "appearance_attrs": 包含以下 8 个中文外貌属性键的对象（每项 6-45 字，严禁出现一次性动作或背景）：\n'
        f"{attr_lines}\n"
        '- "consistency_prompt": 用于 AI 绘图的跨镜头角色一致性提示词（120-320 字，中文），'
        "必须与 appearance_attrs 保持一致并按顺序串联上述 8 项，补齐正面/侧面/背面一致的全身比例特征，不要包含一次性动作或背景。\n"
        f'- "image_prompt_en": 与 consistency_prompt 对应的纯英文生图提示词，遵守项目画风与题材。{_image_prompt_guidance(kind)}\n'
        f"创作灵感种子：{base}{avoid_line}"
    )


def _resolve_secret(env_name: str) -> str:
    try:
        value, _ = secret_store.resolve(env_name)
        return value.strip()
    except (secret_store.SecretStoreUnavailable, InvalidTag, ValueError, TypeError):
        return ""


def _match_ollama_model(models: list[str], explicit_model: str) -> str | None:
    norm = explicit_model.strip()
    if not norm:
        return None
    alt = norm[:-7] if norm.endswith(":latest") else f"{norm}:latest"
    return next((m for m in models if m == norm or m == alt), None)


def _pick_ollama_model(models: list[str], explicit_model: str | None) -> str:
    if explicit_model:
        hit = _match_ollama_model(models, explicit_model)
        if hit:
            return hit
    return models[0]


def _extract_ollama_models(tags: object) -> list[str]:
    if not isinstance(tags, dict):
        return []
    raw_models = tags.get("models")
    if not isinstance(raw_models, list):
        return []
    out: list[str] = []
    for m in raw_models:
        if isinstance(m, dict):
            name = m.get("name")
            if isinstance(name, str):
                out.append(name)
    return out


def _ollama_endpoint_and_model(explicit_model: str | None, deadline: float) -> tuple[str, str]:
    candidates: list[tuple[str, bool]] = []
    online_with_models = False
    for inst in engine_instances.instances():
        if inst["engine_code"] != "ollama" or not inst["enabled"]:
            continue
        endpoint = str(inst["endpoint"] or "").rstrip("/")
        if not endpoint:
            continue
        try:
            parsed = urlsplit(endpoint)
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                continue
        except ValueError:
            continue
        is_local = (parsed.hostname or "").lower() in _LOOPBACK_HOSTS
        candidates.append((endpoint, is_local))
        try:
            tags = _request(endpoint + "/api/tags", label="Ollama", deadline=deadline, idle=2.5)
        except _VisionError:
            continue
        models = _extract_ollama_models(tags)
        if models:
            online_with_models = True
            if explicit_model:
                hit = _match_ollama_model(models, explicit_model)
                if hit:
                    return endpoint, hit
                continue
            return endpoint, models[0]

    launch_note = ""
    if _ALLOW_AUTO_START.get():
        local_endpoints = [ep for ep, is_local in candidates if is_local]
        for endpoint in local_endpoints:
            with _OLLAMA_LAUNCH_LOCK:
                result = engine_launch.launch("ollama", endpoint)
            if not result.reachable:
                launch_note = result.message
                continue
            try:
                tags = _request(endpoint + "/api/tags", label="Ollama",
                                deadline=min(deadline, time.monotonic() + 5), idle=3.0)
            except _VisionError:
                continue
            models = _extract_ollama_models(tags)
            if models:
                online_with_models = True
                if result.started:
                    _OLLAMA_STARTED.set(True)
                if explicit_model:
                    hit = _match_ollama_model(models, explicit_model)
                    if hit:
                        return endpoint, hit
                    continue
                return endpoint, models[0]
            launch_note = "已启动本地 Ollama，但尚未拉取任何文本模型"

    if explicit_model and online_with_models:
        raise _VisionError(
            422,
            f"已启用的 Ollama 实例中未找到指定模型「{explicit_model}」，请确认模型名称或先拉取该模型",
        )
    if launch_note:
        raise _VisionError(
            503,
            f"未找到可用的 Ollama 文本模型（自动拉起结果：{launch_note}），请检查模型或切换云端通道",
            unavailable=True,
        )
    raise _VisionError(503, "未找到可用的 Ollama 文本模型，请检查本地实例或切换云端通道", unavailable=True)


def _run_ollama(instruction: str, model: str | None, deadline: float) -> tuple[str, str]:
    endpoint, chosen = _ollama_endpoint_and_model(model, min(deadline, time.monotonic() + 6))
    result = _request(endpoint + "/api/chat", label="Ollama", deadline=deadline, idle=90, body={
        "model": chosen,
        "messages": [{"role": "user", "content": instruction}],
        "format": "json", "think": False, "stream": False,
        "options": {"temperature": 0.9, "num_predict": 2048},
    })
    if not isinstance(result, dict):
        raise _VisionError(502, "Ollama 返回格式无效")
    msg = result.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    return (content if isinstance(content, str) else ""), chosen


def _run_deepseek(instruction: str, model: str | None, deadline: float) -> tuple[str, str]:
    key = _resolve_secret("DEEPSEEK_API_KEY")
    if not key:
        raise _VisionError(424, "未配置 DEEPSEEK_API_KEY", unavailable=True)
    chosen = model or _DEFAULT_DEEPSEEK_MODEL
    base = (os.environ.get("DEEPSEEK_BASE_URL") or cloud_run.DEFAULT_DEEPSEEK_BASE).rstrip("/")
    result = _request(f"{base}/chat/completions", label="DeepSeek", deadline=deadline, idle=60, token=key, body={
        "model": chosen,
        "messages": [{"role": "user", "content": instruction}],
        "temperature": 0.9,
        "max_tokens": 2048,
        "response_format": {"type": "json_object"},
    })
    choices = result.get("choices") if isinstance(result, dict) else None
    first = choices[0] if isinstance(choices, list) and choices else None
    msg = first.get("message") if isinstance(first, dict) else None
    raw_content = msg.get("content") if isinstance(msg, dict) else None
    text = raw_content if isinstance(raw_content, str) else ""
    return (text if key not in text else ""), chosen


def _run_gemini(instruction: str, model: str | None, deadline: float) -> tuple[str, str]:
    key = _resolve_secret("GEMINI_API_KEY")
    if not key:
        raise _VisionError(424, "未配置 GEMINI_API_KEY", unavailable=True)
    chosen = model or _DEFAULT_GEMINI_MODEL
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", chosen):
        raise _VisionError(422, "Gemini 模型名称格式无效")
    base = (os.environ.get("GEMINI_BASE_URL") or cloud_run.DEFAULT_GEMINI_BASE).rstrip("/")
    gen_config: dict = {"temperature": 0.9, "maxOutputTokens": 2048, "responseMimeType": "application/json"}
    tcfg = cloud_run.gemini_thinking_config(chosen, thinking=False)
    if tcfg:
        gen_config["thinkingConfig"] = tcfg
    result = _request(
        f"{base}/v1beta/models/{chosen}:generateContent",
        label="Gemini", deadline=deadline, idle=75,
        extra_headers={"x-goog-api-key": key},
        body={"contents": [{"role": "user", "parts": [{"text": instruction}]}], "generationConfig": gen_config},
    )
    text, _reason, _ = cloud_run.gemini_extract_text(result)
    return (text if key not in text else ""), chosen


def _run_chatgpt(user_id: int, project_id: int, instruction: str,
                 model: str | None, deadline: float) -> tuple[str, str]:
    try:
        token = chatgpt_plan.access_token(user_id, timeout=15)
    except (OSError, ValueError, TypeError, KeyError):
        raise _VisionError(424, "ChatGPT 授权不可用", unavailable=True) from None
    chosen = model or "gpt-6.1-terra"
    metrics: dict = {}
    started = time.monotonic()
    state = "failed"
    try:
        result = _request(f"{chatgpt_plan.RESOURCE}/responses", label="ChatGPT", deadline=deadline,
                          idle=60, responses=True, token=token, metrics=metrics, body={
            "model": chosen, "store": False, "stream": True,
            "instructions": "按用户指定的任务处理动漫资产设定，只输出要求的 JSON 对象。",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": instruction}]}],
        })
        state = "ready"
        return (result if isinstance(result, str) and token not in result else ""), chosen
    finally:
        chatgpt_usage.record(
            user_id, project_id, chosen, state=state, source="random_character",
            duration_ms=max(0, round((time.monotonic() - started) * 1000)), metrics=metrics,
        )


def _decode_json_object(raw: str, kind: AssetKind = "character") -> dict:
    cleaned = re.sub(r"\A\s*```[\w-]*\s*|\s*```\s*\Z", "", (raw or "").strip())
    if not cleaned:
        raise _VisionError(502, "模型返回内容为空，请重试")
    if _CREDENTIAL.search(cleaned):
        raise _VisionError(502, "模型返回了无法安全使用的内容")
    try:
        obj = json.loads(cleaned)
    except (ValueError, RecursionError):
        label = ASSET_KINDS[kind]
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            raise _VisionError(502, f"模型未返回有效 JSON 格式的{label}设定，请重试") from None
        try:
            obj = json.loads(match.group(0))
        except (ValueError, RecursionError):
            raise _VisionError(502, f"模型返回的{label} JSON 无法解析，请重试") from None
    if not isinstance(obj, dict):
        raise _VisionError(502, "模型返回格式无效，请重试")
    return obj


def _parse_character_json(raw: str, kind: AssetKind = "character") -> dict:
    obj = _decode_json_object(raw, kind)
    name = str(obj.get("name") or "").strip()[:60]
    summary = str(obj.get("summary") or "").strip()[:500]
    attrs = clean_appearance_attrs(obj.get("appearance_attrs"), kind)
    prompt = str(obj.get("consistency_prompt") or "").strip()[:1000]
    if not prompt and attrs:
        prompt = compose_consistency_prompt(attrs, kind)[:1000]
    prompt_en = str(obj.get("image_prompt_en") or "").strip()[:3000]
    maybe_tags = obj.get("tags")
    raw_tags: list = maybe_tags if isinstance(maybe_tags, list) else []
    tags = [str(t).strip()[:20] for t in raw_tags if str(t).strip()][:10]
    maybe_aliases = obj.get("aliases")
    raw_aliases: list = maybe_aliases if isinstance(maybe_aliases, list) else []
    aliases = [str(a).strip()[:30] for a in raw_aliases if str(a).strip()][:6]
    if not name or not prompt:
        raise _VisionError(502, f"模型生成的{ASSET_KINDS[kind]}名称或提示词为空，请点击再试一次")
    return {
        "name": name, "summary": summary, "tags": tags,
        "aliases": aliases, "appearance_attrs": attrs,
        "consistency_prompt": prompt, "image_prompt_en": prompt_en,
    }


def _parse_reroll_attr_json(raw: str, field: str, kind: AssetKind = "character") -> str:
    obj = _decode_json_object(raw, kind)
    val = str(obj.get("value") or obj.get(field) or "").strip()[:200]
    if not val:
        raise _VisionError(502, "模型未生成有效的属性描述，请再试一次")
    return val


def _pick_cloud_provider() -> tuple[str, str | None]:
    slot = provider_repo.slot("text", "cloud")
    if slot is not None and slot["enabled"] and (slot["provider"] or "").strip():
        return str(slot["provider"]).strip(), (slot["model"] or "").strip() or None
    for reg in model_center.registrations():
        if reg["capability"] == "text" and reg["backend"] == "cloud" and reg["enabled"]:
            return str(reg["provider"]).strip(), (reg["model_code"] or "").strip() or None
    return "", None


def _execute_text_json(project_id: int, user_id: int, instruction: str,
                       *, execution_mode: str, provider_code: str | None,
                       model_code: str | None, allow_auto_start: bool,
                       parser, kind: AssetKind = "character"):
    """统一的四通道文本 JSON 执行与重试入口。"""
    if not _MAX_REQUESTS.acquire(blocking=False):
        raise ContentOperationError(503, "当前 AI 生成请求较多，请稍后重试")
    allow_tok = _ALLOW_AUTO_START.set(allow_auto_start)
    started_tok = _OLLAMA_STARTED.set(False)
    try:
        deadline = time.monotonic() + _TOTAL_SECONDS
        provider = (provider_code or "").strip().lower()
        model = (model_code or "").strip() or None
        label = ASSET_KINDS[kind]
        concept = "角色人设" if kind == "character" else f"{label}设定"

        def finish(runner, used_provider: str):
            last_err: _VisionError | None = None
            for attempt in range(2):
                try:
                    raw, used_model = runner()
                except _VisionError as exc:
                    if exc.status_code != 504:
                        raise
                    if used_provider == "ollama":
                        detail = f"生成{concept}超时，本地模型首次加载可能较慢，请稍后重试或切换其他文本模型"
                    else:
                        detail = (f"云端模型（{used_provider}）生成{concept}超时，请稍后重试或切换较快的模型，"
                                  "例如 gemini-4-hydrogen、gemini-3.8-flash 或 gemini-3-flash-preview")
                    raise ContentOperationError(504, detail) from None
                try:
                    return parser(raw), used_provider, used_model, (
                        used_provider == "ollama" and _OLLAMA_STARTED.get()
                    )
                except _VisionError as exc:
                    if exc.status_code != 502 or attempt == 1 or (deadline - time.monotonic()) < 15:
                        raise
                    last_err = exc
            assert last_err is not None
            raise last_err

        if execution_mode == "local" or provider == "ollama":
            return finish(lambda: _run_ollama(instruction, model, deadline), "ollama")

        if execution_mode == "cloud":
            default_p, default_m = _pick_cloud_provider()
            target_p = provider or default_p
            target_m = model or (default_m if target_p == default_p else None)
            if target_p == "deepseek":
                return finish(lambda: _run_deepseek(instruction, target_m, deadline), "deepseek")
            if target_p == "gemini":
                return finish(lambda: _run_gemini(instruction, target_m, deadline), "gemini")
            if target_p == "chatgpt":
                return finish(lambda: _run_chatgpt(user_id, project_id, instruction, target_m, deadline), "chatgpt")
            raise ContentOperationError(422, f"随机{label}暂不支持云端通道「{target_p or '未配置'}」，请切回本地 Ollama、DeepSeek 或 Gemini")

        # auto: 本地 Ollama 优先，其次已配置的云端文本通道
        try:
            return finish(lambda: _run_ollama(instruction, model, deadline), "ollama")
        except _VisionError as exc:
            if not exc.unavailable:
                raise
        cloud_p, cloud_m = _pick_cloud_provider()
        if cloud_p == "deepseek" and _resolve_secret("DEEPSEEK_API_KEY"):
            return finish(lambda: _run_deepseek(instruction, cloud_m, deadline), "deepseek")
        if cloud_p == "gemini" and _resolve_secret("GEMINI_API_KEY"):
            return finish(lambda: _run_gemini(instruction, cloud_m, deadline), "gemini")
        if _resolve_secret("DEEPSEEK_API_KEY"):
            return finish(lambda: _run_deepseek(instruction, None, deadline), "deepseek")
        if _resolve_secret("GEMINI_API_KEY"):
            return finish(lambda: _run_gemini(instruction, None, deadline), "gemini")
        try:
            return finish(lambda: _run_chatgpt(user_id, project_id, instruction, None, deadline), "chatgpt")
        except _VisionError as exc:
            if not exc.unavailable:
                raise
        raise _VisionError(503, "暂无可用的文本模型通道，请先在「模型中心」配置 Ollama 或云端文本模型")
    finally:
        _ALLOW_AUTO_START.reset(allow_tok)
        _OLLAMA_STARTED.reset(started_tok)
        _MAX_REQUESTS.release()


def _project_style(project_id: int) -> tuple[str, str, str]:
    from repositories.projects import projects as project_repo
    row = project_repo.get(project_id)
    project = dict(row) if row is not None else {}
    return (
        project.get("art_style") or "2d",
        project.get("genre_style") or "anime_fantasy",
        project.get("style_notes") or "",
    )


def random_character(project_id: int, user_id: int,
                     payload: AssetRandomCharacterIn,
                     *, allow_auto_start: bool = False) -> AssetRandomCharacterOut:
    kind = payload.kind
    existing = [str(r["name"]) for r in assets.list_visible(project_id, kind=kind)
                if r["name"]]
    art_style, genre_style, style_notes = _project_style(project_id)
    instruction = _seed_hint(
        payload.theme, existing,
        art_style=art_style, genre_style=genre_style, style_notes=style_notes, kind=kind,
    )
    parsed, used_provider, used_model, auto_started = _execute_text_json(
        project_id, user_id, instruction,
        execution_mode=payload.execution_mode,
        provider_code=payload.provider_code,
        model_code=payload.model_code,
        allow_auto_start=allow_auto_start,
        parser=lambda raw: _parse_character_json(raw, kind),
        kind=kind,
    )
    return AssetRandomCharacterOut(
        provider=used_provider, model=used_model,
        ollama_auto_started=auto_started, **parsed,
    )


_MALE_HINT_RE = re.compile(r"(?:成年男|青年男|中年男|老年男|男性|男童|男修|少年|俊朗|刚毅|硬朗|胡须|胡茬|喉结|男装)")
_FEMALE_HINT_RE = re.compile(r"(?:成年女|青年女|中年女|老年女|女性|女童|女修|少女|御姐|萝莉|淑女|娇媚|抹胸|襦裙|凤钗|步摇|女装)")


def _infer_gender_lock(cleaned: dict[str, str], summary: str, theme: str) -> str:
    """从当前角色属性、简介与灵感词中推断需要锁定的性别（male/female/''）。"""
    body_age = cleaned.get("body_age", "")
    if body_age:
        has_male = "男" in body_age or bool(_MALE_HINT_RE.search(body_age))
        has_female = "女" in body_age or bool(_FEMALE_HINT_RE.search(body_age))
        if has_male and not has_female:
            return "male"
        if has_female and not has_male:
            return "female"
    corpus = "\n".join([*cleaned.values(), summary, theme])
    has_male = bool(_MALE_HINT_RE.search(corpus))
    has_female = bool(_FEMALE_HINT_RE.search(corpus))
    if has_male and not has_female:
        return "male"
    if has_female and not has_male:
        return "female"
    return ""


def _reroll_hint(payload: AssetRerollAttrIn, *, art_style: str,
                 genre_style: str, style_notes: str) -> str:
    if genre_style not in _GENRE_GUIDANCE:
        genre_style = "anime_fantasy"
    kind = payload.kind
    label = ASSET_KINDS[kind]
    is_character = kind == "character"
    specs = ATTR_SPECS_BY_KIND[kind]
    field_label, hint = next((name, hint) for key, name, hint in specs if key == payload.field)
    style_rule = _asset_style_rule(art_style, kind)
    cleaned = clean_appearance_attrs(payload.current_attrs, kind)
    current_val = cleaned.get(payload.field, "")
    context_lines = [
        f"- {name}：{cleaned[key]}"
        for key, name, _ in specs if key != payload.field and key in cleaned
    ]
    context_block = "\n".join(context_lines) if context_lines else "（暂无其他已填属性）"
    notes = style_notes.strip()
    notes_line = f"项目风格备注：{notes}\n" if notes else ""
    name = payload.name.strip() or f"未命名{label}"
    summary = payload.summary.strip()
    theme = payload.theme.strip()
    name_label = "角色名" if is_character else "资产名"
    summary_label = "角色简介" if is_character else f"{label}设定"
    summary_line = f"{summary_label}：{summary}\n" if summary else ""
    old_line = f"当前「{field_label}」为：「{current_val}」，请给出明显不同、更有新意的新方案。\n" if current_val else ""
    theme_line = f"灵感关键词：{theme}\n" if theme else ""
    gender_lock = _infer_gender_lock(cleaned, summary, theme) if is_character else ""
    if gender_lock == "male":
        gender_line = (
            "【性别与体态硬约束】当前角色为男性。无论重设哪个部位，新方案必须严格符合男性角色特征，"
            "严禁出现任何女性化描述（如长裙、抹胸、女式发髻/步摇、娇媚妆容、少女体型等）；"
            "若重设「年龄段与体型」，必须保留「成年男性/少年/青年男性」等明确男性标识。\n"
        )
    elif gender_lock == "female":
        gender_line = (
            "【性别与体态硬约束】当前角色为女性。无论重设哪个部位，新方案必须严格符合女性角色特征，"
            "严禁出现任何男性化描述；若重设「年龄段与体型」，必须保留「成年女性/少女」等明确女性标识。\n"
        )
    else:
        gender_line = ""
    attribute = "外貌属性" if is_character else "视觉属性"
    genre_line = (
        f"本项目题材锁定为【{genre_style}】：{_GENRE_GUIDANCE[genre_style]}"
        if is_character else f"本项目题材锁定为【{genre_style}】。{_CONCEPT_GUIDANCE[kind]}"
    )
    context_intro = (
        "已固定的其他外貌属性（新结果必须与总体人设及下列部位协调一致、不冲突）："
        if is_character else f"已固定的其他视觉属性（新结果必须与{label}设定及下列属性协调一致）："
    )
    exclusions = "动作、字段名标签" if kind == "scene" else "动作、背景或字段名标签"
    return (
        f"你是一位专业动漫{label}设定师。请仅重设{label}的单个{attribute}，只输出严格 JSON 对象，不要输出任何额外说明或 Markdown。\n"
        f"{style_rule}\n"
        f"{genre_line}\n"
        f"{notes_line}"
        f"{name_label}：{name}\n"
        f"{summary_line}"
        f"{theme_line}"
        f"{gender_line}"
        f"{context_intro}\n"
        f"{context_block}\n"
        f"{old_line}"
        f"需要重设的唯一字段为「{field_label}」（写作要求：{hint}）。\n"
        f'请只输出 JSON：{{"value": "6-45字中文纯视觉描述，不要包含{exclusions}"}}'
    )


def reroll_character_attribute(project_id: int, user_id: int,
                               payload: AssetRerollAttrIn,
                               *, allow_auto_start: bool = False) -> AssetRerollAttrOut:
    art_style, genre_style, style_notes = _project_style(project_id)
    instruction = _reroll_hint(
        payload, art_style=art_style, genre_style=genre_style, style_notes=style_notes,
    )
    value, used_provider, used_model, auto_started = _execute_text_json(
        project_id, user_id, instruction,
        execution_mode=payload.execution_mode,
        provider_code=payload.provider_code,
        model_code=payload.model_code,
        allow_auto_start=allow_auto_start,
        parser=lambda raw: _parse_reroll_attr_json(raw, payload.field, payload.kind),
        kind=payload.kind,
    )
    return AssetRerollAttrOut(
        field=payload.field, value=value,
        provider=used_provider, model=used_model,
        ollama_auto_started=auto_started,
    )


def _english_prompt(parsed: dict) -> str:
    value = parsed.get("image_prompt_en")
    if not isinstance(value, str):
        raise _VisionError(502, "模型未返回英文生图提示词")
    prompt = " ".join(value.split())
    if not re.search(r"[A-Za-z]", prompt) or any(c.isalpha() and not c.isascii() for c in prompt):
        raise _VisionError(502, "模型须返回纯英文生图提示词")
    return prompt


def _check_comma_phrases(english: str) -> None:
    phrases = english.split(",")
    if len(phrases) < 2 or not all(phrase.strip() for phrase in phrases):
        raise _VisionError(502, "英文生图提示词须使用英文逗号分隔短语")


def _parse_refine_prompt_json(raw: str, kind: AssetKind) -> tuple[str, str]:
    parsed = _decode_json_object(raw, kind)
    prompt = parsed.get("prompt") or parsed.get("value") or parsed.get("consistency_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise _VisionError(502, "模型未返回有效的提示词内容")
    english = _english_prompt(parsed)
    words = len(re.findall(r"[A-Za-z]+(?:[-'’][A-Za-z]+)*", english))
    if not 50 <= words <= 180:
        raise _VisionError(502, "润色后的英文生图提示词须为 50–180 词")
    # 旧版润色结果允许非逗号格式；扩展词数区间沿用翻译接口的短语格式。
    if words > 140:
        _check_comma_phrases(english)
    return prompt.strip()[:1000], english


def refine_asset_prompt(project_id: int, user_id: int,
                      payload: AssetRefinePromptIn,
                      *, allow_auto_start: bool = False) -> AssetRefinePromptOut:
    art_style, genre_style, style_notes = _project_style(project_id)
    if genre_style not in _GENRE_GUIDANCE:
        genre_style = "anime_fantasy"
    kind = payload.kind
    style_rule = _asset_style_rule(art_style, kind)
    kind_label = ASSET_KINDS[kind]
    genre_rule = _GENRE_GUIDANCE[genre_style] if kind == "character" else _CONCEPT_GUIDANCE[kind]
    notes = style_notes.strip()
    notes_line = f"项目风格备注：{notes}\n" if notes else ""
    req_instr = payload.instruction.strip() or (
        f"请扩写并润色为可直接用于生图的{kind_label}一致性描述，突出跨镜头固定不变的外形、配色、材质与特征细节，不要包含一次性动作。"
    )
    prompt_body = (
        f"你是一位专业动漫{kind_label}设定师。请根据以下设定信息扩写或补全视觉提示词，只输出严格 JSON 对象，不要输出额外说明或 Markdown。\n"
        f"{style_rule}\n"
        f"本项目题材锁定为【{genre_style}】：{genre_rule}\n"
        f"{notes_line}"
        f"资产名称：{payload.name.strip() or '未命名'}\n"
        f"{f'资产背景简介：{payload.summary.strip()}' + chr(10) if payload.summary.strip() else ''}"
        f"{f'已有关键词/草稿：{payload.draft_prompt.strip()}' + chr(10) if payload.draft_prompt.strip() else ''}"
        f"具体写作要求：{req_instr}\n"
        '请只输出 JSON：{"prompt": "扩写后的纯中文视觉描述文本", '
        f'"image_prompt_en": "与润色后的中文逐项对应的纯英文生图提示词。{_image_prompt_guidance(kind)}"}}'
    )
    (prompt, english), used_provider, used_model, auto_started = _execute_text_json(
        project_id, user_id, prompt_body,
        execution_mode=payload.execution_mode,
        provider_code=payload.provider_code,
        model_code=payload.model_code,
        allow_auto_start=allow_auto_start,
        parser=lambda raw: _parse_refine_prompt_json(raw, payload.kind),
        kind=payload.kind,
    )
    return AssetRefinePromptOut(
        prompt=prompt, image_prompt_en=english,
        provider=used_provider, model=used_model,
        ollama_auto_started=auto_started,
    )


def translate_asset_prompt(project_id: int, user_id: int, payload: AssetTranslatePromptIn,
                           *, allow_auto_start: bool = False) -> AssetTranslatePromptOut:
    kind = payload.kind
    instruction = (
        f"将以下{ASSET_KINDS[kind]}的中文一致性提示词翻译为纯英文生图提示词。{_image_prompt_guidance(kind)}"
        "上述要素仅翻译原文已有的内容，忠实保留视觉细节与画风，不为凑词数添加新设定。"
        '只输出 JSON 对象 {"image_prompt_en": "..."}，不要附说明。\n'
        f"中文一致性提示词：{payload.consistency_prompt}"
    )

    def parse(raw: str) -> str:
        english = _english_prompt(_decode_json_object(raw, kind))
        _check_comma_phrases(english)
        return english

    english, provider, model, _ = _execute_text_json(
        project_id, user_id, instruction, execution_mode=payload.execution_mode,
        provider_code=payload.provider_code, model_code=payload.model_code,
        allow_auto_start=allow_auto_start, parser=parse, kind=kind,
    )
    return AssetTranslatePromptOut(image_prompt_en=english, provider=provider, model=model)
