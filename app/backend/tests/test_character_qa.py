"""角色形象批量质检接口测试：验证表情撞脸、顶部留白不足与关键视图缺失。"""
import json

from PIL import Image, ImageDraw

from config import FILES_DIR
from db import get_conn


def test_角色形象质检接口_检出贴顶撞脸与缺视图(as_role, fresh_project):
    editor = as_role("editor")
    project_id = fresh_project()
    asset_id = editor.post(f"/api/projects/{project_id}/assets", json={
        "kind": "character",
        "name": "测试角色",
        "summary": "古风男修",
    }).json()["id"]

    folder = FILES_DIR / str(asset_id)
    folder.mkdir(parents=True, exist_ok=True)

    # 1. 面部特写：顶部画一个黑色方块贴边，触发 top_clipped
    closeup_rel = f"{asset_id}/closeup.png"
    im_close = Image.new("RGB", (128, 128), (255, 255, 255))
    draw = ImageDraw.Draw(im_close)
    draw.rectangle([40, 0, 88, 12], fill=(20, 20, 20))
    draw.ellipse([44, 44, 84, 84], fill=(180, 140, 120))
    im_close.save(FILES_DIR / closeup_rel)

    # 2. 表情·自然微笑：与面部特写几乎完全一致，触发 expression_too_similar
    smile_rel = f"{asset_id}/smile.png"
    im_smile = Image.new("RGB", (128, 128), (255, 255, 255))
    draw2 = ImageDraw.Draw(im_smile)
    draw2.ellipse([44, 44, 84, 84], fill=(180, 140, 120))
    im_smile.save(FILES_DIR / smile_rel)

    with get_conn() as conn:
        conn.execute(
            "UPDATE asset SET ref_images = ?, image_purposes = ? WHERE id = ?",
            (
                json.dumps([closeup_rel, smile_rel]),
                json.dumps({closeup_rel: "面部特写", smile_rel: "表情·自然微笑"}),
                asset_id,
            ),
        )

    res = editor.get(f"/api/projects/{project_id}/assets/character-qa")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["scanned_characters"] == 1
    assert body["issue_characters"] == 1
    codes = {i["code"] for i in body["items"][0]["issues"]}
    assert {"missing_slots", "top_clipped", "expression_too_similar"} <= codes
