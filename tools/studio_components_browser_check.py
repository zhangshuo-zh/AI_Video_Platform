"""校验离线组件样本、实际主题颜色、控件状态、键盘和窄屏记录。"""

import argparse
import base64
import time
from pathlib import Path

import proto_cdp_check as browser

PROBE = r"""
(()=>{
 const rect = e=>e.getBoundingClientRect();
 const nodes = [...document.querySelectorAll('#samples :is(button,input,select,textarea,h1,h2,td,p,.chip)')];
 const colors=[...document.querySelectorAll('code')].map(e=>e.textContent);
 const pairs=[...document.querySelectorAll('#samples .chip,#samples button.primary')];
 const lum=rgb=>rgb.match(/\d+/g).slice(0,3).reduce((v,n,i)=>{
   const k=n/255;
   return v+[.2126,.7152,.0722][i]*(k<=.04045?k/12.92:((k+.055)/1.055)**2.4);
 },.05);
 const field=document.getElementById('note'),placeholder=getComputedStyle(field,'::placeholder');
 const textRatio=lum(placeholder.color)/lum(getComputedStyle(field).backgroundColor);
 const selected=getComputedStyle(q('tbody button[aria-pressed=true]'));
 const preview=q('#preview'), primary=getComputedStyle(preview);
 const ratios=pairs.flatMap(e=>{
   const s=getComputedStyle(e);
   const backgrounds=s.backgroundImage==='none'?[s.backgroundColor]:s.backgroundImage.match(/rgb\([^)]+\)/g);
   return backgrounds.map(bg=>{const r=lum(s.color)/lum(bg);return Math.max(r,1/r)});
 });
 // 先保留禁用按钮的对比度，再经真实输入事件激活预览，避免把已选项当作主操作。
 const input=value=>{field.value=value;field.dispatchEvent(new Event('input'));};
 const disabled=preview.disabled;
 input('校样');
 const ratio=lum(primary.webkitTextFillColor)/lum(primary.backgroundColor);
 const enabled=!preview.disabled && primary.backgroundImage==='none';
 const actual=Math.max(ratio,1/ratio);
 const accent=getComputedStyle(document.querySelectorAll('#palette i')[2]).backgroundColor;
 const solid=primary.backgroundColor===accent && selected.backgroundColor===getComputedStyle(q('tbody tr.sel')).backgroundColor
   && selected.backgroundColor!==primary.backgroundColor && selected.borderColor===selected.color;
 input('');
 return {
   disabled,enabled,solid,actual,
   trial:document.documentElement.dataset.theme, colors, minimum:Math.min(...ratios,actual),
   placeholder:Math.max(textRatio,1/textRatio),opacity:placeholder.opacity,
   spill:document.documentElement.scrollWidth-document.documentElement.clientWidth,
   lost:nodes.filter(n=>rect(n).left < -1 || rect(n).right>innerWidth+1 || !rect(n).width).map(n=>n.textContent),
   mode:getComputedStyle(document.querySelector('tbody tr')).display,
   h:Math.min(...[...document.querySelectorAll('#samples button')].map(n=>rect(n).height))
 };
})()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("需要开启断言")
    proc, c = browser.launch_browser()
    try:
        c.cmd("Page.enable")
        c.cmd("Runtime.enable")
        c.cmd(
            "Page.navigate",
            url=Path(__file__).with_name("studio_components.html").resolve().as_uri(),
        )
        js = c.eval
        deadline = time.monotonic() + 8
        while not js(
            "document.querySelectorAll('#palette code').length===6 && document.readyState==='complete'"
        ):
            assert time.monotonic() < deadline, "样本未就绪"
            time.sleep(0.05)
        if args.mutation:
            js("document.documentElement.style.setProperty('--accent','var(--accent-fg)')")
        for theme, accent in [("night", "#ffcd8c"), ("day", "#93400c")]:
            for w in (1440, 1280, 1024, 861, 860, 768, 640, 390, 320, 2560):
                c.cmd(
                    "Emulation.setDeviceMetricsOverride",
                    width=w,
                    height=900,
                    deviceScaleFactor=1,
                    mobile=w <= 640,
                )
                js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
                data = js(PROBE)
                assert data["trial"] == theme and data["spill"] == 0 and not data["lost"], (w, data)
                assert data["mode"] == ("grid" if w <= 860 else "table-row"), (w, data)
                assert data["h"] >= (44 if w <= 640 else 36), (w, data)
                assert data["disabled"] and data["enabled"] and data["solid"], data
                if args.mutation:
                    assert data["actual"] < 1.01 and data["minimum"] < 1.01, data
                    print("主操作前景与背景同色，反向验证命中")
                    return
                assert data["minimum"] >= 4.5 and data["colors"][2] == accent, data
                assert data["placeholder"] >= 4.5 and data["opacity"] == "1", data
                if args.screenshots and w in (1440, 390, 768):
                    args.screenshots.mkdir(parents=True, exist_ok=True)
                    png = c.cmd("Page.captureScreenshot", format="png")["data"]
                    (args.screenshots / f"{theme}-{w}.png").write_bytes(base64.b64decode(png))
            print(theme, "10 组，状态与主操作最低对比度", round(data["minimum"], 2))
            js("""(async()=>{
              q('#switch').click();
              const selected=q('tbody button[aria-pressed=true]');
              await Promise.allSettled(selected.getAnimations().map(a=>a.finished));
            })()""")
        assert js("q('#preview').disabled")
        js(
            "q('#note').value='核对';q('#note').dispatchEvent(new Event('input'));q('tbody tr:nth-child(2) button').click()"
        )
        assert js("!q('#note').value && q('#preview').disabled")
        js("q('tbody tr button').click();q('#preview').focus();q('#preview').click()")
        assert js(
            "q('#ask').open && q('#excerpt').textContent.includes('核对') && q('#ask').contains(document.activeElement)"
        )
        for event in ("keyDown", "keyUp"):
            c.cmd(
                "Input.dispatchKeyEvent",
                type=event,
                key="Escape",
                code="Escape",
                windowsVirtualKeyCode=27,
            )
        assert js(
            "!q('#ask').open && document.activeElement===q('#preview') && !q('#state').textContent"
        )
        assert js("q('#retry').click();q('#retry').disabled")
        assert js(
            "new Promise(r=>setTimeout(()=>r(!q('#retry').disabled && q('#mark').textContent==='暂无报告'),800))"
        )
        print("切镜草稿、禁用、取消返回焦点、失败恢复均通过")
    finally:
        c.s.close()
        browser.H.stop(proc)


if __name__ == "__main__":
    main()
