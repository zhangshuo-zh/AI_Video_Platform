"""各视图的桌面与窄屏排版。仅临时项目，可用 --screenshots 保存截图与可见行数。"""

import argparse
import json
import re
import time
from pathlib import Path

import navigation_contract as navigation
import production_browser_check as bc

MEASURE = r"""(() => {
  const root=document.querySelector('#view-root'),rect=el=>el.getBoundingClientRect();
  const shown=el => el.getClientRects().length && getComputedStyle(el).visibility!=='hidden' &&
    !el.closest('[inert],[hidden],.modal,.drawer,dialog');
  const all=s=>[...root.querySelectorAll(s)].filter(shown);
  const records=all('tbody>tr,[role="row"],[data-job-id],.asset-card');
  const visible=records.filter(el=>rect(el).bottom<=innerHeight && rect(el).top>0);
  const labels=all('h1,h2,h3,.page-title,.card-title,th,td,p,label,button,.hint,small');
  const settingsTab='.ss-page .page-head button.sub-chip';
  const text=labels.filter(el=>el.matches(settingsTab) ||
    (el.innerText.trim()&&[...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())));
  const sizes={},small=[];
  for(const el of text) {
    let px=getComputedStyle(el).fontSize;
    // 设置窄屏以 ::before 展示短名称。只有匹配且可见时才用其字号，否则按原来的 0px 报错。
    if(px==='0px' && el.matches(settingsTab)) {
      const short=el.dataset.shortLabel?.trim(), before=getComputedStyle(el,'::before');
      if(short && before.content===JSON.stringify(short) && before.display!=='none' &&
        before.visibility==='visible' && Number(before.opacity)>0) px=before.fontSize;
    }
    sizes[px]=(sizes[px]||0)+1;
    if(parseFloat(px)<12) small.push(el);
  }
  const table=all('table').length;
  const final=all('h1,h2,.page-title')[0];
  const edge=all('*').filter(el=>{
    if (rect(el).right<=document.documentElement.clientWidth+2 || rect(el).width<1 || rect(el).top>innerHeight) return false;
    for(let n=el.parentElement;n&&n!==root;n=n.parentElement)
      if (['auto','scroll','hidden','clip'].includes(getComputedStyle(n).overflowX)) return false;
    return true;
  }).slice(0,4);
  const tag=el=>el.tagName.toLowerCase()+(el.id?'#'+el.id:'.'+[...el.classList].slice(0,2).join('.'));
  return {
   selected:[...document.querySelectorAll('#nav .nav-item[aria-current]')].map(el=>el.dataset.v),
   route:document.body.dataset.view,theme:document.documentElement.dataset.theme,
   width:document.documentElement.clientWidth,height:document.documentElement.clientHeight,heading:final?getComputedStyle(final).fontSize:'—',
   spill:Math.max(0,document.documentElement.scrollWidth-innerWidth,root.scrollWidth-root.clientWidth),
   tables:table,rows:records.length,visible:visible.length,labels:text.length,under12:small.length,sizes,
   examples:[...new Set(small.map(tag))].slice(0,5),edge:edge.map(tag),errors:window.__errs||[]};
})()"""


def measure(output, frontend=None, widths=False, desktop=False, subpages=False):
    if output:
        output.mkdir(exist_ok=True, parents=True)
    rows = []
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        pid = bc.api("/api/projects", token, "POST", {"name": "布局采样"})["id"]
        eid = bc.api(
            f"/api/projects/{pid}/episodes", token, "POST", {"title": "第一集"}
        )["id"]
        aid = bc.api(
            f"/api/projects/{pid}/assets",
            token,
            "POST",
            {
                "kind": "character",
                "name": "晏生",
                "summary": "测量用角色",
                "consistency_prompt": "",
                "aliases": [],
                "tags": [],
                "scope": "project",
            },
        )["id"]
        for i in range(5):
            sid = bc.api(
                f"/api/episodes/{eid}/shots",
                token,
                "POST",
                {
                    "summary": f"第 {i + 1} 镜",
                    "prompt": "傍晚，一盏灯笼",
                    "duration": 5,
                    "asset_ids": [aid],
                },
            )["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
        bc.mc.go(c, bc.BASE + "/#production")
        assert bc.wait_for(c, "document.body.dataset.view==='production'", timeout=7)
        modules = c.eval(
            "(async()=> (await import('/js/modules.js')).MODULES.map(({id,label,subs,hidden})=>({id,label,subs,hidden})))()"
        )
        print("入口", len(modules), flush=True)
        navigation.check_module_routes(modules)
        viewports = [("day", 1280, 720), ("night", 390, 600)]
        if desktop:
            viewports = [
                (mode, w, h)
                for w, h in ((1280, 720), (1440, 900), (1920, 1080))
                for mode in ("day", "night")
            ] + [("night", 390, 600)]
        if widths:
            viewports += [("day", 320, 568), ("night", 640, 360)]
        targets = [
            {"id": m["id"], "sub": i, "label": m["label"] + " · " + sub}
            for m in modules
            for i, sub in enumerate(m["subs"])
        ]
        pages = [(theme, w, h, modules) for theme, w, h in viewports]
        if subpages:
            # 按模块校验，避免某页丢失、另一模块多一页时总数碰巧不变。
            expected = {
                "writing": 3, "assets": 3, "knowledge": 5, "generate": 1,
                "pipeline": 3, "audio": 4, "review": 3, "composition": 1,
                "models": 6, "agents": 2, "system-config": 5,
            }
            actual = {(t["id"], t["sub"]) for t in targets}
            wanted = {(name, i) for name, count in expected.items() for i in range(count)}
            assert actual == wanted and len(targets) == len(wanted), (
                "具名子页覆盖", wanted - actual, actual - wanted, len(targets)
            )
            pages += [(theme, 1440, 900, targets) for theme in ("day", "night")]
        for theme, w, h, group in pages:
            bc.viewport(c, w, h)
            c.cmd("Page.bringToFront")
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
            c.eval(f"document.documentElement.dataset.theme='{theme}'")
            for mod in group:
                name = mod["id"]
                opts = {"param": sid} if name == "shot" else {}
                if "sub" in mod:
                    opts["sub"] = mod["sub"]
                js = (
                    "(async()=>{const {renderView}=await import('/js/router.js');return await renderView("
                    + json.dumps(name)
                    + ","
                    + json.dumps(opts)
                    + ");})()"
                )
                c.eval(js)
                time.sleep(0.6)
                row = c.eval(MEASURE)
                row["name"] = mod["label"]
                assert (
                    row["route"] == name and row["theme"] == theme and not row["errors"]
                ), (
                    mod,
                    str(row)[:480],
                )
                assert row["selected"] == ["writing" if name == "shot" else name], (name, row["selected"])
                suffix = ""
                if "sub" in mod:
                    sub = c.eval(
                        f"(async()=> (await import('/js/navstate.js')).getSub('{name}'))()"
                    )
                    assert sub == mod["sub"], (mod, sub)
                    row["sub"] = sub
                    suffix = f"-{sub}"
                row["image"] = f"{theme}-{w}-{name}{suffix}.png"
                rows.append(row)
                print(
                    theme,
                    name + suffix,
                    "width",
                    w,
                    "spill",
                    row["spill"],
                    "small",
                    row["under12"],
                    flush=True,
                )
                if output:
                    bc.capture(c, output, Path(row["image"]).stem, delay=100)
                    (output / "rows.json").write_text(
                        json.dumps(rows, ensure_ascii=False, indent=2)
                    )
    assert len(rows) == sum(len(group) for _, _, _, group in pages)
    bad = [
        (r["route"], r["theme"], r["width"], r["spill"], r["examples"])
        for r in rows
        if r["spill"] > 2 or r["under12"]
    ]
    assert not bad, ("排版回归", bad)
    print(f"{len(modules)} 个入口完成，未发现根节点横向溢出或采样文字小于 12px")
    if subpages:
        print(f"{len(targets)} 个具名子页已逐项核对 1440 宽下的双主题")
    if not output:
        return
    header = [
        "# 字号与布局采样",
        "",
        f"临时项目含 1 集、5 镜和 1 个角色，未调用模型。每组视口打开 {len(modules)} 个默认入口。小字为采到的标题、表头、说明和操作等直接文本中小于 12px 的元素数，包含部分非关键元数据。系统设置的窄屏标签按实际显示的短名称测量。可见行只统计表体与带有明确行标记的元素，卡片类页面可能为 0。外溢取页面及内容根节点超出可用宽度的最大值，内层横滚与浮层需结合截图复核。本表用于同条件比较，不作为完整业务或无障碍验收。",
        "",
        "| 入口 | 主题 | 首个标题 | 可见行 / 总行 | 小字 / 文本 | 外溢像素 |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        header.append(
            f"| [{r['name']}]({r['image']}) | {r['theme']} · {r['width']} | {r['heading']} | {r['visible']} / {r['rows']} | {r['under12']} / {r['labels']} | {r['spill']} |"
        )
    (output / "采样.md").write_text("\n".join(header) + "\n")
    print("已采样", len(rows), "个页面状态")


def check_inline_sizes():
    # 行内字号会绕过公共样式。画面标记的线条宽度及 SVG 比例仍由媒体组件维护。
    root = Path(__file__).resolve().parents[1] / "app/frontend/js"
    small = re.compile(r"font-size\s*:\s*(?:[0-9]|1[01])(?:\.\d+)?px\b", re.IGNORECASE)
    found = [
        str(path.relative_to(root))
        for path in root.rglob("*.js")
        if small.search(path.read_text())
    ]
    assert not found, ("行内文字小于 12px", found)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--extra-widths", action="store_true")
    parser.add_argument(
        "--desktop", action="store_true", help="三档桌面同尺寸双主题对照，保留窄屏"
    )
    parser.add_argument(
        "--subpages", action="store_true", help="追加全部具名子页的双主题核对"
    )
    parser.add_argument("--mutation", choices=["asset"])
    args = parser.parse_args()
    check_inline_sizes()
    if args.mutation:
        with bc.mutated_frontend(
            "css/ui-pages.css",
            ".view .asset-row-meta { max-width: 100%; flex-wrap: wrap }",
            ".view .asset-row-meta { min-width: 480px }",
        ) as broken:
            try:
                measure(None, frontend=broken)
            except AssertionError as exc:
                if (
                    not exc.args
                    or not isinstance(exc.args[0], tuple)
                    or exc.args[0][0] != "排版回归"
                ):
                    raise
                assert any(row[0] == "assets" and row[3] > 2 for row in exc.args[0][1])
                print("已拦截资产列表横向溢出")
            else:
                raise AssertionError("未识别资产列表横向溢出")
    else:
        measure(
            args.screenshots,
            widths=args.extra_widths,
            desktop=args.desktop,
            subpages=args.subpages,
        )
