"""隔离空库 + Chrome，检查同名来源、形态、锁定、模型限制与按镜更新。"""
import argparse
import base64
import io
import os
from pathlib import Path

import production_browser_check as bc


RECORDER = """
localStorage.setItem('fv.theme', 'day');
window.q = selector => document.querySelector(selector);
window.qa = selector => [...document.querySelectorAll(selector)];
window.click = selector => q(selector).click();
window.fill = (selector, value) => {
  const el = q(selector);
  el.value = value;
  el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', {bubbles:true}));
};
window.writes = [];
const send = window.fetch;
window.fetch = (url, opts) => {
  if (String(url).endsWith('/scene-references') && opts?.method === 'POST') writes.push(JSON.parse(opts.body));
  return send(url, opts);
};
"""


def seed(token):
    # 隔离环境在服务启动前生效，之后才能导入后端文件处理模块。
    from config import FILES_DIR
    from services.asset_media import upload_variant_image

    assert FILES_DIR.resolve() == (bc.mc.TMP / "files").resolve()

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="场景参考试点")
    eid = post(f"/api/projects/{pid}/episodes", title="海岸")
    paths = f"/api/episodes/{eid}/shots"
    ids = [post(paths, summary=text, prompt="海浪声") for text in ("背影", "回眸", "下船")]
    for scope in ("global", "project"):
        aid = post(f"/api/projects/{pid}/assets", kind="character", name="岑听澜", scope=scope)
    images = []
    for name, fixture in (("海岸披肩", "brand-user-alpha.png"), ("常服", "brand-mascot.png")):
        png = (bc.mc.H.FRONTEND / "img" / fixture).read_bytes()
        vid = post(f"/api/assets/{aid}/variants", variant_type="outfit", name=name)
        path = upload_variant_image(vid, aid, io.BytesIO(png), "image/png").ref_images[0]
        bc.api(f"/api/assets/{aid}/image-purpose", token, "PUT",
               {"variant_id": vid, "path": path, "purpose": "侧面"})
        images.append(path)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return paths, ids, aid, images


def check(c, token, out):
    path, ids, aid, images = seed(token)

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=7), (expr, c.eval(
            "[location.hash,window.__errs,writes,q('.scene-refs')?.innerText,q('#sr-error')?.innerText]"))

    def viewport(width):
        c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=900, deviceScaleFactor=1, mobile=False)
        assert c.eval("q('.scene-refs').scrollWidth <= q('.scene-refs').clientWidth+1"), f"{width}px 弹窗横向溢出"
        if out:
            out.mkdir(parents=True, exist_ok=True)
            wait("qa('#sr-slots img').every(i=>i.naturalWidth>0)")
            wait("q('.scene-refs').getAnimations({subtree:true}).every(a=>a.playState!=='running')")
            (out / f"scene-refs-{width}.png").write_bytes(base64.b64decode(c.cmd("Page.captureScreenshot", format="png")["data"]))

    def open_dialog():
        c.eval("click('#shot-scene-refs')")
        wait("!!q('#sr-search')")

    def first(index):
        c.eval(f"""click('[data-first="{index}"]')""")

    def apply():
        c.eval("window.prior=q('#shot-scene-refs');click('#sr-review')")
        wait("!!q('#sr-confirm:not([hidden])')")
        c.eval("click('#sr-apply')")
        wait("!q('.scene-refs') && !!q('#shot-scene-refs') && prior!==q('#shot-scene-refs')")

    bc.mc.go(c, f"{bc.mc.BASE}/#writing/2")
    if os.environ.get("FASTVIDEO_PILOT_SCENE_REFS") == "0":
        wait("!!q('[data-edit-shot]') && !q('#shot-scene-refs')")
        print("通过 · 后端关闭试点，原有分镜编辑保留")
        return
    wait("!!q('#shot-scene-refs')")
    c.eval("qa('.shot-pick').slice(0,2).forEach(el=>el.click())")
    open_dialog()
    c.eval("fill('#sr-search','@岑听澜')")
    assert c.eval("qa('#sr-assets option').length===2 && ['全局','项目'].every(t=>q('#sr-assets').innerText.includes(t))")
    c.eval(f"fill('#sr-assets','{aid}');fill('#sr-name','海岸回眸')")
    wait("qa('#sr-gallery img').length===2 && qa('#sr-gallery img').every(i=>i.naturalWidth>0)")
    assert c.eval("['版本','海岸披肩','侧面','常服'].every(t=>q('#sr-gallery').innerText.includes(t))")
    first(0)
    c.eval("""click('[data-last="1"]');fill('#sr-model','mlx-video/wan2.2-t2v-a14b')""")
    assert c.eval("q('#sr-review').disabled && q('#sr-state').innerText.includes('仅文字')"), "文字模型误放行"
    c.eval("fill('#sr-model','mlx-video/wan2.2-i2v-a14b')")
    assert c.eval("q('#sr-state').innerText.includes('未传图') && q('#sr-slots').innerText.includes('暂无')")
    # 白天使用原生选择器，切换主题时由应用增强下拉框，再缩窄检查像素宽度残留。
    viewport(390)
    viewport(1280)
    c.eval("click('.topbar [data-theme-toggle]')")
    wait("!!q('#sr-model')?.closest('.fv-pick')")
    viewport(390)
    viewport(1280)
    c.eval("click('#sr-review');click('#sr-back')")
    assert c.eval("writes.length===0 && !q('#sr-edit').hidden"), "确认前写入"
    apply()
    original = bc.api(path, token)
    assert [(r["first_frame_image"], r["last_frame_image"]) for r in original] == [
        tuple(images), tuple(images), ("", "")], "误改未选镜头"
    print("通过 · 区分同名来源和形态，缩略图、用途与版本可见，双主题窄宽屏无溢出，纯文字模型拦截")
    open_dialog()
    c.eval("fill('#sr-presets','0')")
    wait("qa('#sr-slots img').length===2 && qa('#sr-shots strong').length===2")
    c.eval(f"""qa('#sr-shots input').forEach(el=>{{if(el.checked !== (+el.value==={ids[0]}))el.click()}})""")
    first(1)
    c.eval("click('#sr-clear')")
    apply()
    changed = bc.api(path, token)
    assert changed[0]["first_frame_image"] == changed[0]["last_frame_image"] == images[1]
    assert original[1:] == changed[1:], "更新触及未勾选镜头"
    assert c.eval("writes.length===2 && !!writes[1].expected_version")
    print("通过 · 按镜确认后锁定，两镜命中只更新一镜，其余镜头与既有尾帧不变")

    from config import FILES_DIR
    open_dialog()
    c.eval("fill('#sr-presets','0')")
    wait("!!q('#sr-slots img') && !q('#sr-review').disabled")
    c.eval("click('#sr-review')")
    (FILES_DIR / images[1]).unlink()
    c.eval("click('#sr-apply')")
    wait("q('#sr-error').textContent.includes('失效') && !q('#sr-back').disabled")
    assert bc.api(path, token) == changed, "来源失效后误更新"
    c.eval("click('#sr-back');click('#sr-refresh')")
    wait("q('#sr-state').textContent.includes('失效') && q('#sr-review').disabled")
    wait("!!q('[data-first]')")
    first(0)
    assert c.eval("!q('#sr-review').disabled"), "来源失效后无法重选"
    c.eval("q('.scene-refs').close()")
    wait("!q('.scene-refs')")
    c.eval("""(async()=>{const {store}=await import('/js/store.js');
      store.pilots.scene_refs=false;click('[data-shot-view="grid"]')})()""")
    wait("!!q('[data-shot-list=grid]') && !q('#shot-scene-refs')")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 确认期间来源失效拦截写入，刷新后可重选，开关关闭后回到普通分镜")


def main(frontend=None, out=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (cdp, token):
        check(cdp, token, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutation", choices=["selection"])
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/views/writing-scene-refs.js", "targets: chosen().map", "targets: shots.map") as copy:
            try:
                main(copy)
            except AssertionError as exc:
                assert "误改未选镜头" in str(exc), exc
                print("成功拦截 · 误改未选镜头")
            else:
                raise AssertionError("未拦截未选镜头被修改")
    else:
        main(out=args.screenshots)
