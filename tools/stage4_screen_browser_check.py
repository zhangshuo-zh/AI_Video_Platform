"""空库实片检查选片墙、单镜快捷键与断点恢复、跨镜剪点变更和复核。"""

from __future__ import annotations

import argparse
import json
import time
from contextlib import closing
from pathlib import Path

import artifact_binding_browser_check as binding
import continuity_browser_check as continuity
import production_browser_check as bc
from nav_keyboard_browser_check import press

RECORDER = (
    binding.RECORDER
    + """
window.instanceID = crypto.randomUUID();
window.shotWrites=[];
const sendScreenRequest=window.fetch;
window.fetch=(input, init={})=>{
  const path=new URL(input.url || input, location.href).pathname;
  const method=(init.method||input.method||'GET').toUpperCase();
  if (method!=='GET' && path.startsWith('/api/shots/')) shotWrites.push([method,path]);
  return sendScreenRequest(input,init);
};
window.reviewVideo=()=>q('#sw-review-target video');
window.typeNote=text=>{
  const field=q('#sw-review-note');
  field.focus();
  field.value=text;
  field.dispatchEvent(new Event('input',{bubbles:true}));
};
window.wallVideos=()=>qa('.r4-grid video');
// readyState=4 的首拍仍可能只有透明像素。等三路都能绘出首帧，颜色与件号独立断言。
window.wallPixels=()=>wallVideos().map(v=>{
  if(v.readyState<2 || v.seeking || !v.videoWidth) return [];
  const ctx=document.createElement('canvas').getContext('2d');
  ctx.drawImage(v,0,0,1,1);
  return Array.from(ctx.getImageData(0,0,1,1).data);
});
window.framePair=()=>qa('.ct-screen img').length===2 && qa('.ct-screen img').every(i=>i.complete && i.naturalWidth);
window.fits=()=>[q('.room4'),...qa('.r4-grid article:not([hidden])')].every(el=>
  el && el.clientWidth>0 && el.scrollWidth <= el.clientWidth+1);
window.hitPoint=el=>{
  el.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
  const rect=el.getBoundingClientRect(),x=rect.x+rect.width/2,y=rect.y+rect.height/2;
  return el.contains(document.elementFromPoint(x,y)) ? [x,y] : null;
};
"""
)


def run(c, token, screenshots):
    sid, job, _, _ = binding.seed(token)
    before = bc.api(f"/api/shots/{sid}/workbench", token)
    bc.api(
        f"/api/episodes/{before['episode_id']}/shots",
        token,
        "POST",
        {"summary": "后镜", "duration": 1},
    )
    before_signs = bc.api(f"/api/jobs/{job}/review", token)["signatures"]
    assert not before_signs
    bc.viewport(c, 1440, 900)
    bc.mc.go(c, bc.BASE + f"/#shot/0/a{sid}")

    def wait(test, label):
        deadline = time.monotonic() + 7
        while time.monotonic() < deadline:
            if c.eval(f"Boolean({test})") is True:
                assert c.eval("window.__errs.length===0"), c.eval("window.__errs")
                print("通过", label, flush=True)
                return
            time.sleep(0.05)
        raise AssertionError(
            label,
            test,
            c.eval("""[location.hash,window.__errs,q('[data-review-file]')?.value,
          reviewVideo()?.currentTime,reviewVideo()?.src,q('#sw-review-note')?.value,
          q('.room4')?.innerText.slice(-240),document.body.innerText.slice(-160)]"""),
        )

    def click(selector):
        s = json.dumps(selector)
        wait("visible(q(" + s + "))", selector)
        c.eval("q(" + s + ").click()")

    def digit(n):
        for event in ["keyDown", "keyUp"]:
            c.cmd(
                "Input.dispatchKeyEvent",
                type=event,
                key=str(n),
                code=f"Digit{n}",
                windowsVirtualKeyCode=48 + n,
                nativeVirtualKeyCode=48 + n,
            )

    def reload(ready):
        instance = c.eval("window.instanceID")
        assert instance and c.eval("window.__errs.length===0"), c.eval("window.__errs")
        # 只在新文档及对应工作区挂载后检查实例和业务状态。
        bc.mc.reload_document(c, ready, timeout=7)
        wait(
            f"window.instanceID && instanceID!=='{instance}' && document.readyState==='complete'",
            "文档更新",
        )

    wait("visible(q('[data-review-file]')) && !reviewVideo()", "多件未定时不默认选片")
    click("[data-wall]")
    wait(
        "wallVideos().length===3 && wallVideos().every(v=>v.readyState>=2)",
        "三件视频均解码",
    )
    wait("wallVideos().length===3 && wallPixels().every(pixel=>pixel[3]===255)", "三路首帧像素均可读")
    assert c.eval(f"""wallVideos()[0].currentSrc.endsWith('/jobs/{job}/artifacts/0') &&
        wallVideos()[1].currentSrc.endsWith('/jobs/{job}/artifacts/1') &&
        isBlue(wallVideos()[1]) && !isBlue(wallVideos()[0]) &&
        wallPixels().every(([r,g,b,a],i)=>a===255 && (i===0 ? r>220 && b<20 && g<20 :
          i===1 ? b>220 && r<20 && g<20 : g>100 && r<20 && b<20))"""), (
        "选片墙文件和红蓝绿画面顺序", c.eval("[wallVideos().map(v=>v.currentSrc),wallPixels()]")
    )
    click(".r4-wall [data-play]")
    wait(
        "wallVideos().every(v=>!v.paused && v.muted && v.currentTime>.05)",
        "实际静音同步播放",
    )
    click(".r4-wall [data-play]")
    wait("wallVideos().every(v=>v.paused)", "三窗联动暂停")
    c.eval("""const progress=q('.r4-wall [type=range]'); progress.value='500';
           progress.dispatchEvent(new Event('input',{bubbles:true}));""")
    wait(
        "wallVideos().every(v=>!v.seeking && Math.abs(v.currentTime/v.duration-.5)<.001)",
        "三窗对齐半程",
    )
    click(".r4-wall [data-frame='1']")
    wait(
        """wallVideos().every(v=>!v.seeking && Math.abs(v.currentTime/v.duration-
            wallVideos()[0].currentTime/wallVideos()[0].duration)<.001) &&
            Math.floor(wallVideos()[0].currentTime*24)===13""",
        "选片墙按首窗帧率联动",
    )
    c.eval(
        "change('.r4-grid article:nth-child(2) select','首选');change('.r4-wall [data-count]',2)"
    )
    wait("wallVideos().length===2 && isBlue(wallVideos()[1])", "双窗选片")
    c.eval("window.previous=wallVideos()")
    click(".r4-wall [data-next]")
    wait(
        "wallVideos().length===1 && previous.every(v=>v.paused&&!v.isConnected&&!v.hasAttribute('src'))",
        "翻组释放原媒体",
    )
    click(".r4-wall [data-prev]")
    click(".r4-wall [data-blind]")
    wait(
        "qa('.r4-grid select').every(s=>!s.value) && !visible(q('.r4-grid [data-view]'))",
        "盲看隐藏原有标记与审核按钮",
    )
    click(".r4-wall [data-blind]")
    c.eval("change('.r4-wall [data-filter]','首选')")
    wait("wallVideos().length===1 && isBlue(wallVideos()[0])", "筛选回到同一作业蓝片")
    c.eval("change('.r4-wall [data-filter]','');change('.r4-wall [data-count]',4)")
    wait(
        "wallVideos().length===3 && wallVideos().every(v=>v.readyState>=2)", "四窗恢复"
    )
    for width, height in [
        (2560, 1440),
        (1280, 800),
        (820, 1180),
        (390, 844),
        (320, 640),
    ]:
        bc.viewport(c, width, height)
        wait("window.innerWidth===" + str(width), "窗口 " + str(width))
        bc.capture(c, screenshots, f"wall-{width}")
        print(
            "宽度",
            c.eval(
                """[q('.room4'),...qa('.r4-grid article')].map(el=>[el.clientWidth,el.scrollWidth])"""
            ),
        )
        wait("fits()", f"{width} 选片卡片不溢出")
        wait(
            """qa('.r4-grid [data-view],.r4-grid [data-cut]').length===6 &&
            qa('.r4-grid [data-view],.r4-grid [data-cut],.r4-transport [data-play]').every(hitPoint)""",
            f"{width} 滚动后审核、对比和播放按钮可点击",
        )
        c.eval("q('.room4').scrollTop=0")
    bc.viewport(c, 1440, 900)
    point = c.eval("""window.old=wallVideos();
         const view=old.find(v=>isBlue(v)).closest('article').querySelector('[data-view]');
         view.addEventListener('click', e=>window.trusted=e.isTrusted, {once:true});
         hitPoint(view)""")
    assert point, "审核蓝片入口被遮挡"
    for event in ["mousePressed", "mouseReleased"]:
        c.cmd(
            "Input.dispatchMouseEvent",
            type=event,
            x=point[0],
            y=point[1],
            button="left",
            clickCount=1,
        )
    wait(
        "window.trusted===true && old.every(v=>v.paused&&!v.isConnected&&!v.hasAttribute('src')) && isBlue(reviewVideo()) && inspected==='1'",
        "交给原审核入口且定位第二件",
    )
    click("[data-screen]")
    c.eval("typeNote('蓝片草稿');reviewVideo().currentTime=.36")
    wait(
        "!reviewVideo().seeking && Math.abs(reviewVideo().currentTime-.36)<.01",
        "蓝片定位",
    )
    press(c, "ArrowRight")
    assert c.eval(
        "document.activeElement===q('#sw-review-note') && Math.abs(reviewVideo().currentTime-.36)<.01"
    )
    c.eval("document.activeElement.blur()")
    press(c, "ArrowRight")
    wait(
        "!reviewVideo().seeking && Math.floor(reviewVideo().currentTime*24)===9",
        "连续审片逐帧步进",
    )
    wait(
        "!q('[data-ri-add]').hidden && visible(q('[data-step=next]'))",
        "可标记并存在下一镜",
    )
    for event in ["keyDown", "keyUp"]:
        c.cmd(
            "Input.dispatchKeyEvent",
            type=event,
            key="m",
            code="KeyM",
            windowsVirtualKeyCode=77,
            nativeVirtualKeyCode=77,
        )
    wait("visible(q('.ri-editor textarea'))", "M 进入画面标记")
    press(c, "ArrowRight")
    wait("q('.ri-position').textContent.includes('51')", "方向键移动标记")
    c.eval(
        "window.edit=q('.ri-editor textarea'); edit.value='仅草稿';q('[data-ri-cancel]').focus()"
    )
    press(c, "ArrowRight")
    assert c.eval(
        f"location.hash.endsWith('/a{sid}') && edit.isConnected && edit.value==='仅草稿'"
    ), "画面问题草稿时禁止换镜"
    click("[data-step=next]")
    assert c.eval(
        f"location.hash.endsWith('/a{sid}') && edit.isConnected && edit.value==='仅草稿'"
    ), "选镜带保护画面问题"
    for action in ["[data-jsign=returned]", "[data-jsign=rejected]", "#sw-back"]:
        click(action)
        if c.eval("!!window.signBody"):
            wait("!edit.isConnected", "发现签字后未提交画面问题编辑器被销毁")
            signed = bc.api(f"/api/jobs/{job}/review", token)["signatures"]
            print("误签回读", [(s["anchor"], s["decision"]) for s in signed])
            raise AssertionError("存在画面问题草稿时误签", action)
        assert c.eval(f"""location.hash.endsWith('/a{sid}') && edit.isConnected && edit.value==='仅草稿'
                        && q('#sw-review-note').value==='蓝片草稿' && isBlue(reviewVideo())"""), (
            action
        )
    assert before_signs == bc.api(f"/api/jobs/{job}/review", token)["signatures"]
    print("通过 画面问题编辑时阻止退回、驳回与离开，不发送签字")
    c.eval("shotWrites.length=0")
    click("#sw-ab-review")
    click("#sw-ab-modal [data-adopt]:enabled")
    assert not c.eval("shotWrites"), ("画面问题未保存时误采用", c.eval("shotWrites"))
    click("#sw-ab-close")
    c.eval("change('[data-frame-capture=review] select','self')")
    assert c.eval("q('[data-frame-capture=review] select').value==='self'")
    click("[data-frame-capture=review] button")
    assert not c.eval("window.frame || shotWrites.length"), "画面问题未保存时误覆盖尾帧"
    click("[data-panel=preview]")
    c.eval("""window.setTrim=value=>{
         const input=q('#sw-trim-in-num'); input.value=value;
         input.dispatchEvent(new Event('input',{bubbles:true}));
    };setTrim('120')""")
    click("#sw-trim-save")
    assert not c.eval("shotWrites"), (
        "画面问题未保存时误保存粗剪",
        c.eval("shotWrites"),
    )
    c.eval("setTrim('0')")
    click("[data-panel=review]")
    wait(
        "edit.isConnected && edit.value==='仅草稿' && isBlue(reviewVideo())",
        "采用、写入尾帧和保存粗剪均保护编辑中问题",
    )
    c.eval("change('[data-frame-capture=review] select','save')")
    click("[data-frame-capture=review] button")
    wait(
        """window.frame?.artifact_index===1 && visible(q('[data-frame-capture=review] a[download]'))
           && edit.isConnected && edit.value==='仅草稿'""",
        "问题编辑中仍能单独截取当前件，不覆盖引用",
    )
    click("[data-ri-cancel]")
    c.eval("""document.activeElement.blur();document.body.dispatchEvent(new KeyboardEvent('keydown',
             {key:'ArrowRight',keyCode:229,bubbles:true,cancelable:true}))""")
    assert c.eval(f"location.hash.endsWith('/a{sid}') && isBlue(reviewVideo())"), (
        "输入法组合时不误换镜"
    )
    digit(1)
    wait(
        "window.inspected==='0' && !isBlue(reviewVideo()) && q('#sw-review-note')?.value===''",
        "数字 1 回到同作业第一件且不串稿",
    )
    c.eval("typeNote('红片草稿');document.activeElement.blur()")
    digit(2)
    wait(
        "isBlue(reviewVideo()) && q('#sw-review-note')?.value==='蓝片草稿'",
        "数字 2 恢复蓝片草稿",
    )
    c.eval("reviewVideo().currentTime=.54")
    wait(
        "!reviewVideo().seeking && Math.abs(reviewVideo().currentTime-.54)<.01",
        "定位后强制刷新",
    )
    reload("#sw-review-target video")
    wait(
        "isBlue(reviewVideo()) && q('#sw-review-note')?.value==='蓝片草稿' && Math.abs(reviewVideo().currentTime-.54)<.01 && reviewVideo().paused",
        "刷新还原作业、件号、时间、草稿和暂停状态",
    )
    c.cmd("Network.enable")
    c.cmd("Network.setBlockedURLs", urls=[f"*/api/jobs/{job}/artifacts/1*"])
    try:
        reload("#sw-review-target video")
        wait(
            "reviewVideo()?.error && !reviewVideo().readyState && q('#sw-review-note')?.value==='蓝片草稿'",
            "模拟视频暂时不可用，审核意见仍保留",
        )
    finally:
        c.cmd("Network.setBlockedURLs", urls=[])
    reload("#sw-review-target video")
    wait(
        "isBlue(reviewVideo()) && Math.abs(reviewVideo().currentTime-.54)<.01 && reviewVideo().paused",
        "网络恢复后继续上次有效位置",
    )
    c.eval("reviewVideo().currentTime=0")
    wait("!reviewVideo().seeking && reviewVideo().currentTime===0", "主动定位片头")
    reload("#sw-review-target video")
    wait(
        "isBlue(reviewVideo()) && reviewVideo().currentTime===0 && reviewVideo().paused",
        "允许主动回到片头",
    )
    digit(1)
    wait(
        "window.inspected==='0' && q('#sw-review-note')?.value==='红片草稿'",
        "第一件意见保留",
    )
    click("[data-panel=preview]")
    c.eval("""window.num=q('#sw-trim-in-num');num.value='240';num.dispatchEvent(new Event('input',{bubbles:true}));
        q('#sw-stage-player').currentTime=.42""")
    wait(
        "q('#sw-stage-player').currentTime===.42 && !q('#sw-stage-player').seeking",
        "粗剪中断前定位",
    )
    reload("#sw-stage-player")
    wait(
        "visible(q('#sw-stage-player')) && Math.abs(q('#sw-stage-player').currentTime-.42)<.01 && q('#sw-trim-in-num').value==='240'",
        "粗剪草稿与正式版位置还原",
    )
    assert not c.eval("window.signBody || window.savedCheck || window.__errs.length")
    after = bc.api(f"/api/shots/{sid}/workbench", token)
    assert before["setting"] == after["setting"]
    assert before["videos"]["adopted"] == after["videos"]["adopted"]
    assert before_signs == bc.api(f"/api/jobs/{job}/review", token)["signatures"]
    print("通过 真实回读确认未自动采用、签字或保存粗剪")

    digit(2)
    wait(
        "isBlue(reviewVideo()) && q('#sw-review-note')?.value==='蓝片草稿'",
        "签字前确认第二件",
    )
    click("[data-jsign=returned]")
    wait(
        "window.signBody?.anchor==='artifact:1' && visible(q('#sw-rework'))",
        "取消问题编辑后可明确退回第二件",
    )
    (signed,) = bc.api(f"/api/jobs/{job}/review", token)["signatures"]
    assert (signed["anchor"], signed["decision"], signed["note"]) == (
        "artifact:1",
        "returned",
        "蓝片草稿",
    ), signed
    digit(1)
    wait(
        "window.inspected==='0' && q('#sw-review-note')?.value==='红片草稿'",
        "退回第二件后第一件的独立草稿仍在",
    )

    _, _, shots, _, _ = continuity.seed(token)
    bc.mc.go(c, bc.BASE + "/#writing/2")
    click("[data-continuity]")
    wait("framePair() && q('#ct-pair').selectedIndex===0", "跨镜取帧")
    click("[data-ct-seen]")
    wait("framePair() && q('#ct-pair').selectedIndex===1", "下一切点")
    click("[data-ct-seen]")
    wait(
        "visible(q('[data-ct-redo]')) && q('#ct-status').textContent.includes('2 / 2')",
        "全组核对",
    )
    click("[data-ct-redo]")
    wait(
        "framePair() && q('#ct-status').textContent.includes('1 / 2') && q('#ct-pair').selectedIndex===1",
        "仅撤销一组",
    )
    click("[data-ct-seen]")
    click("[data-ct-close]")
    first = bc.api(f"/api/shots/{shots[0]}/workbench", token)["setting"]
    assert first["trim_out_ms"] == 1400
    bc.api(
        f"/api/shots/{shots[0]}",
        token,
        "PATCH",
        {"trim_out_ms": 1200, "expected_revision": first["revision"]},
    )
    reload("button[data-continuity]")
    click("[data-continuity]")
    wait(
        """framePair() && q('#ct-status').textContent.includes('素材已变') &&
           q('#ct-status').textContent.includes('1 / 2') && q('#ct-pair').selectedIndex===0 &&
           q('#ct-pair').options[1].textContent.startsWith('✓') &&
           parseFloat(q('.ct-frames output').textContent)===1.12""",
        "剪点变化只重置受影响组并重新取帧",
    )
    click("[data-ct-seen]")
    wait("q('#ct-status').textContent.includes('2 / 2')", "完成变化组的复核")
    status = c.eval("q('#ct-status').textContent")
    assert "请复核" not in status, status
    click("[data-ct-close]")
    middle = bc.api(f"/api/shots/{shots[1]}/workbench", token)["setting"]
    bc.api(
        f"/api/shots/{shots[1]}",
        token,
        "PATCH",
        {"trim_in_ms": 800, "expected_revision": middle["revision"]},
    )
    click("[data-continuity]")
    wait(
        "framePair() && q('#ct-status').textContent.includes('0 / 2') && q('#ct-status').textContent.includes('请复核')",
        "中镜变更同时影响两个切点",
    )
    click("[data-ct-seen]")
    wait(
        "framePair() && q('#ct-pair').selectedIndex===1 && q('#ct-status').textContent.includes('请复核')",
        "尚有变化组未复核",
    )
    reload("button[data-continuity]")
    click("[data-continuity]")
    wait(
        "framePair() && q('#ct-pair').selectedIndex===1 && q('#ct-status').textContent.includes('请复核') && q('#ct-status').textContent.includes('1 / 2')",
        "刷新继续提示未复核切点",
    )
    click("[data-ct-seen]")
    wait(
        "!q('#ct-status').textContent.includes('请复核') && q('#ct-status').textContent.includes('2 / 2')",
        "全部处理后解除提示",
    )
    assert not c.dialogs and not c.eval("window.__errs")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    p.add_argument("--screenshots", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise RuntimeError("要求启用断言")
    with (
        bc.isolated_browser(RECORDER, frontend=args.frontend) as (c, token),
        closing(c.s),
    ):
        run(c, token, args.screenshots)


if __name__ == "__main__":
    main()
