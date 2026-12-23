"""空库验收用的四类声音。可选目录仅从本机读取，默认生成短测试音。"""
import io
import math
import os
import wave
from array import array
from pathlib import Path


def _sample(name, seconds, hz):
    folder = os.getenv("FASTVIDEO_CHECK_VOICES")
    if folder and (path := Path(folder, name + ".wav")).is_file():
        return io.BytesIO(path.read_bytes())
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(array("h", (int(1000*math.sin(i*hz*math.tau/16000))
                                    for i in range(int(16000*seconds)))).tobytes())
    data.seek(0)
    return data


def seed_audio(pid, eid, rows, aid, admin):
    from db import get_conn
    from repositories.audio import clips
    from repositories.content import profiles
    from services.audio import audio_upload

    sid = rows[3][0]
    with get_conn() as conn:
        conn.execute("UPDATE shot SET summary=summary || ? WHERE id=?",
                     (" · 「等一下，潮水的方向变了。」", sid))
    profiles.upsert(aid, biography="听潮人", personality="警觉", growth_arc="", text_prompt="",
                    tts_voice="清亮女声", tts_mood="压低声音，短促", tts_rate=1.05)
    result = {}
    for name, shot, kind, person, text, seconds, hz in (
        ("a", sid, "dialogue", "岑听澜", "等一下，潮水的方向变了。", 2.34, 330),
        ("b", sid, "dialogue", "岑听澜", "等一下，潮水的方向变了。", 2.56, 440),
        ("prologue", rows[0][0], "narration", "旁白", "日落前，海面一片寂静。", 2.25, 220),
        ("bed", None, "music", "潮声渐起", "海岸黄昏 · 轻柔铺底", 18.25, 110),
        ("chime", rows[2][0], "sfx", "潮汐盘", "铜铃轻响", 1.1, 880),
        ("swell", rows[4][0], "sfx", "涌浪", "水声渐强", 3.2, 196),
    ):
        row = clips.create(project_id=pid, episode_id=eid, shot_id=shot, kind=kind,
                           speaker=person, text=text, created_by=admin)
        audio_upload(row, _sample(name, seconds, hz))
        result[name] = row["id"]
    return result
