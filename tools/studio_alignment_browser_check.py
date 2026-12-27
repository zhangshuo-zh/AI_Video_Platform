"""在空库中跨页测量标题文字、图标、当前集与选集控件的实际坐标。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

ROUTES = (
    ("production", 0, ".studio-production #pb-episode"),
    ("writing", 2, "#shots-split"),
    ("review", 1, ".finish-scope"),
    ("delivery", 0, ".ship-desk [data-film-episode]"),
    ("models", 0, ".ml-center .page-title-wrap .help-icon"),
    ("models", 4, "#wb-panel [data-stage]"),
)
SIZES = ((390, 844), (1280, 800), (1440, 900), (2560, 1440))


# h1 的盒子对齐时，紧凑版图标间距和帮助容器仍可能使文字偏移。
MEASURE = """
(async () => {
  await document.fonts.ready;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const page=q('#view-root .view.on'), head=page.querySelector(':scope > .page-head');
  // 等本次变宽产生的选择器过渡真正结束，再比较不同路由的静止位置。
  const animations=[page,q('#proj-pick'),q('#ep-pick')].flatMap(el=>el.getAnimations());
  await Promise.allSettled(animations.filter(a=>Number.isFinite(a.effect.getTiming().iterations))
    .map(a=>a.finished));
  const title=page.querySelector('h1'), icon=title.querySelector('.cut-icon');
  const rect=el=>el.getBoundingClientRect();
  const xy=el=>[rect(el).x,rect(el).y];
  const visible=(el,area=rect(el))=>{
    const {left,right,top,bottom,width,height}=area;
    return width>0 && height>0 && left>=0 && right<=innerWidth && top>=0 && bottom<=innerHeight
      && el.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2));
  };
  const text=[...title.childNodes].find(n=>n.nodeType===Node.TEXT_NODE && n.textContent.trim());
  const range=document.createRange();
  range.selectNodeContents(text);
  const glyphs=range.getBoundingClientRect();
  const number=q('#cur-episode'), name=q('#cur-episode-title'), button=q('#ep-pick');
  const select=head.querySelector('#pb-episode,[data-film-episode]');
  const field=select?.closest('.fv-pick')?.querySelector('.fv-pick-btn') || select;
  const overflow=[document.documentElement,q('.topbar-in'),q('#view-root'),page,head]
    .filter(el=>el.scrollWidth>el.clientWidth+1)
    .map(el=>[el.id||el.className||el.tagName,el.scrollWidth-el.clientWidth]);
  const covered=[q('#proj-pick'),button,...head.querySelectorAll('button,select')]
    .filter(el=>el.getClientRects().length && !visible(el)).map(el=>el.id||el.className);
  return {
    title:title.textContent.trim(),single:page.querySelectorAll('h1').length===1 && head.contains(title),
    text:[glyphs.x,glyphs.y],icon:icon?.getClientRects().length && visible(title,rect(icon)) ? xy(icon) : null,
    readable:visible(title,glyphs) && glyphs.height<=parseFloat(getComputedStyle(title).lineHeight)+1,
    number:number.textContent,episode:xy(number),intact:visible(button,rect(number))
      && number.scrollWidth<=number.clientWidth+1,
    full:button.getAttribute('aria-label'),name:name?.textContent,
    shown:!!name && visible(button,rect(name)),clipped:!!name && name.scrollWidth>name.clientWidth+1,
    pick:field ? rect(field).x : null,selected:select?.value,enhanced:!!select && field!==select,
    overflow,covered,errors:window.__errs
  };
})()
"""


def run(c, token, folder, theme):
    project = bc.api("/api/projects", token, "POST", {"name": "潮汐试映·" + "远海长镜头" * 11})
    episodes = []
    for title in ("归航", "归航 ·" + "海岸灯塔与海鸥" * 8):
        episode = bc.api(f"/api/projects/{project['id']}/episodes", token, "POST", {"title": title})
        bc.api(
            f"/api/episodes/{episode['id']}/shots",
            token,
            "POST",
            {"summary": "海面", "duration": 4, "prompt": "日出", "asset_ids": []},
        )
        episodes.append(episode)
    bc.api(
        "/api/context", token, "PUT", {"project_id": project["id"], "episode_id": episodes[0]["id"]}
    )
    c.cmd("Page.navigate", url=bc.BASE + "/#production")
    assert bc.wait_for(c, "!!q('#pb-episode')"), c.eval("[location.hash,window.__errs]")
    assert c.eval("document.documentElement.dataset.theme") == theme
    failures = []

    for seq, episode in enumerate(episodes, 1):
        for width, height in SIZES:
            bc.viewport(c, width, height)
            group = f"{width} 第{seq}集"
            rows = []
            for page, tab, selector in ROUTES:
                key = f"{page}-{tab}"
                args = json.dumps({"sub": tab, "episode": episode["id"]})
                assert c.eval(f"""(async()=>{{const {{renderView}}=await import('/js/router.js');
                    return await renderView('{page}',{args})}})()"""), key
                assert bc.wait_for(
                    c, f"document.body.dataset.view==='{page}' && !!q('{selector}')"
                ), (
                    group,
                    key,
                    c.eval("[location.hash,window.__errs,q('#view-root').innerText.slice(0,200)]"),
                )
                row = c.eval(MEASURE)
                rows.append(row)
                print(group, key, json.dumps(row, ensure_ascii=False), flush=True)
                checks = {
                    "唯一标题与可见文字": row["single"] and row["readable"],
                    "图标可见性": bool(row["icon"]) == (width >= 420),
                    "集号完整": row["number"] == f"第 {seq} 集" and row["intact"],
                    "当前集全名": (row["full"] or "").endswith(
                        row["number"] + " · " + episode["title"]
                    ),
                    "大屏集名": width < 1200
                    or (
                        row["shown"]
                        and episode["title"] in (row.get("name") or "")
                        and (seq == 2 or not row["clipped"])
                    ),
                    "工作分集": page not in ("production", "delivery")
                    or (
                        row["pick"] is not None
                        and row.get("selected") == str(episode["id"])
                        and row["enhanced"] == (theme == "night")
                    ),
                    "无横向溢出": not row["overflow"],
                    "控件可命中": not row["covered"],
                    "页面无报错": not row["errors"],
                }
                failures.extend((group, label, key) for label, ok in checks.items() if not ok)
                if seq == 2:
                    bc.capture(c, folder, f"{width}-{key}", delay=0)
            for label in ("text", "icon", "episode"):
                points = [r[label] for r in rows if r[label] is not None]
                if any(max(axis) - min(axis) > 0.5 for axis in zip(*points)):
                    failures.append((group, label, points))
            picks = [r["pick"] for r in rows if r["pick"] is not None]
            if len(picks) != 2 or abs(picks[0] - picks[1]) > 0.5:
                failures.append((group, "选集起点", picks))
    return failures


MUTATIONS = {
    # 让带帮助的标题文字右移 3px，但保持图标与 h1 外框起点不动。
    "gap": (
        "css/studio-chrome.css",
        ".take.view > .page-head > .page-title-wrap {align-items:center}",
        (
            ".take.view > .page-head > .page-title-wrap {align-items:center}"
            ".take.view > .page-head > .page-title-wrap h1 {gap:14px}"
        ),
        "text",
    ),
    "pick": (
        "css/studio-chrome.css",
        ".take.view > .episode-head {row-gap:8px}",
        ".take.view > .episode-head {row-gap:8px} .take.ship-desk > .episode-head .right {padding-left:8px}",
        "选集起点",
    ),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--frontend", type=Path)
    source.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--night", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("禁止跳过断言")
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="0", FASTVIDEO_AUTO_START_WORKER="0")
    theme = "night" if args.night else "day"
    init = f"window.q=s=>document.querySelector(s);localStorage.setItem('fv.theme','{theme}');"
    mutation = MUTATIONS.get(args.mutation)
    frontend = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(args.frontend)
    with frontend as root, bc.isolated_browser(init, frontend=root) as (c, token), closing(c.s):
        failures = run(c, token, args.screenshots, theme)
    if mutation:
        assert {f[1] for f in failures} == {mutation[3]}, failures
        print("指定断言识别了变异", mutation[3], len(failures), "组")
    else:
        assert not failures, failures
        print("页首对齐通过", theme, len(SIZES) * len(ROUTES) * 2, "个实测页面")


if __name__ == "__main__":
    main()
