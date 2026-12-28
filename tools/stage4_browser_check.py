"""第四期浏览器门禁。仅空库、静音色片，确认后运行。每次变异必须被指定的业务断言识别。"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from contextlib import closing
from pathlib import Path

import continuity_browser_check as ct
import production_browser_check as bc
import shot_desk_browser_check as desk
from nav_keyboard_browser_check import press

MUTATIONS = {
    "issue": ("studio/timeline.js", "data.base_version !== review.base_version",
              "false", "版本失效清除旧位置与批注"),
    "resume": ("continuity.js", "else select(memory.group, memory.key);",
               "else select(memory.group, null);", "刷新续接下一组"),
    "artifact": ("studio/continuity-memory.js", "s.jobId, s.artifactVersion, s.mediaIndex",
                 "s.jobId, null, s.mediaIndex", "只失效受影响的切点"),
    "index": ("studio/replacement.js", "if (b.index !== c.artifact_index)",
              "if (false)", "同作业另一件不可冒充"),
    "adjacent": ("studio/cuts.js", "changed.has(left.shot.shot_id) || changed.has(id)",
                 "changed.has(id)", "四镜变化的五处切点"),
    "blind": ("studio/wall.js", "info.innerHTML = hidden ? '' : describe(page[i]);",
              "info.innerHTML = describe(page[i]);", "盲看不露来源"),
    "rank": ("studio/wall.js", "if (filter.value && rank.value !== filter.value)",
             "if (false)", "移除不再符合筛选的候选"),
    "zoom": ("studio/timeline.js", "if (notes.length) observer?.observe",
             "if (false) observer?.observe", "缩小后批注命中区独立"),
    "draft": ("views/shot-workbench.js", "shotDraft(store.user?.id, d, target).read()",
              "null", "强制刷新恢复意见"),
}
RECORDER = ct.RECORDER + """
window.docId=crypto.randomUUID();
localStorage.setItem('fv.theme','day');
window.changes=[];
window.comparisons=[];
const originalFetch=window.fetch;
window.fetch=(input,opts={})=>{
  const path=new URL(input.url||input,location.href).pathname;
  const method=(opts.method||input.method||'GET').toUpperCase();
  if(window.staleReview && method==='GET' && path.endsWith('/review-issues')) {
    return originalFetch(input,opts).then(async r=>{
      const data=await r.json();
      data.base_version='0000000000000000';
      return Response.json(data);
    });
  }
  // 此 POST 消费冻结快照，逐个核对来源与参数。其余写入一律保留。
  if(method==='POST' && /^\\/api\\/compositions\\/\\d+\\/compare$/.test(path)){
    comparisons.push([path,JSON.parse(opts.body)]);
    return originalFetch(input,opts);
  }
  if(method !== 'GET' && /\\/(jobs|review|shots|issue-work|compositions)(\\/|$)/.test(path)) changes.push([method,path]);
  return originalFetch(input,opts);
};
"""


class Rejected(AssertionError):
    pass


def run(c, token, folder):
    import worker
    from tests.test_m3_features import _make_approved_video

    def require(label, result):
        if result is not True:
            print("异常时的请求和页面错误", c.eval("[changes,window.__errs]"), flush=True)
            raise Rejected(label)
        print("通过", label, flush=True)

    def wait(expr, label, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if c.eval(f"Boolean({expr})") is True:
                assert c.eval("window.__errs.length===0"), c.eval("window.__errs")
                return
            time.sleep(.06)
        raise AssertionError(label, expr, c.eval("[location.hash,window.__errs,document.body.innerText.slice(-380)]"))

    def click(selector):
        encoded = json.dumps(selector)
        wait("visible(q(" + encoded + "))", selector)
        c.eval("q(" + encoded + ").click()")

    def real_click(selector):
        encoded = json.dumps(selector)
        c.cmd("Page.bringToFront")
        wait("!document.hidden && document.hasFocus()", "实际前台 "+selector)
        wait("visible(q(" + encoded + "))", selector)
        point = c.eval(f"""(()=>{{
          const button=q({encoded});
          button.scrollIntoView({{block:"center",inline:"nearest",behavior:"instant"}});
          const rect=button.getBoundingClientRect(),x=rect.x+rect.width/2,y=rect.y+rect.height/2;
          return !document.hidden && document.hasFocus() && button.contains(document.elementFromPoint(x,y))?[x,y]:null;
        }})()""")
        assert point, ("控件被遮挡", selector)
        c.eval(f"""q({encoded}).addEventListener("click",event=>window.lastTrusted=event.isTrusted && !document.hidden && document.hasFocus(),{{once:true}});
          window.lastTrusted=false;""")
        for kind in ("mousePressed", "mouseReleased"):
            c.cmd("Input.dispatchMouseEvent", type=kind, x=point[0], y=point[1], button="left", clickCount=1)

        wait("window.lastTrusted===true","真实点击 "+selector)

    def reload(ready):
        old = c.eval("window.docId")
        assert old and c.eval("window.__errs.length===0"), c.eval("window.__errs")
        bc.mc.reload_document(c, ready, timeout=10)
        wait(f"window.docId && docId !== '{old}' && document.readyState==='complete'", "新文档")

    def go(fragment):
        bc.mc.go(c, bc.BASE + "/#" + fragment)
        wait("window.docId && document.readyState==='complete' && !!q('.view.on')", fragment)

    def pure(module, code):
        return c.eval("(async()=>{const lib=await import('/js/studio/" + module + ".js');" + code + "})()")

    pid, eid, shots, _jobs, _ = ct.seed(token)
    bc.viewport(c, 1440, 960)
    go("writing/2")
    require("片尾批注向左收边仍保留原时刻", pure("timeline", """
      const [x,y]=lib.stack([{start:930,end:930},{start:1000,end:1000}],46,1000);
      return x.level!==y.level && x.start===930 && y.start===1000;
    """))
    require("四镜变化的五处切点", pure("cuts", """
      const a=Array.from({length:10},(_,i)=>({seq:i+1,shot_id:i+1}));
      const ranges=lib.changedWindows(a.map((shot,i)=>({shot,start:i*2000,end:(i+1)*2000})),
        {shots:[6,7,8,10].map(shot_id=>({shot_id}))},a);
      return ranges.length===9 && ranges.filter(r=>r.key.includes('/')).map(r=>r.key).join(',')==='5/6,6/7,7/8,8/9,9/10';
    """))
    require("同作业另一件不可冒充", pure("replacement", """
      const t={available:true,capability:'video',candidate:{approved:true,job_id:2,base_version:'v',artifact_index:1}};
      const s={binding:{job_id:2,index:0,version:'v'},review_id:10};
      return lib.replacementStatus(t,s)==='同作业，文件不同';
    """))
    require("同件新版本也须重核", pure("replacement", """
      const t={available:true,capability:'video',candidate:{approved:true,job_id:2,base_version:'v',artifact_index:1}};
      const s={binding:{job_id:2,index:1,version:'v2'},review_id:10};
      if(!lib.replacementStatus(t,s))return false;
      s.binding.version='v';
      return lib.replacementStatus(t,s)==='';
    """))
    require("只失效受影响的切点", pure("continuity-memory", """
      const shots=Array.from({length:21},(_,i)=>({id:i+1,seq:i+1,artifactVersion:'v',jobId:i+1,mediaIndex:0}));
      const cuts=shots.slice(1).map((right,i)=>({left:shots[i],right,key:i+'x'}));
      const boot=()=>lib.continuityMemory(999,11,21,null,shots,{cuts,attention:[],recurring:[]});
      let a=boot();
      cuts.slice(0,12).forEach(p=>a.checked.add('cuts/'+p.key));
      a.save('cuts',cuts[12]);
      if(boot().key!==cuts[12].key)return false;
      shots[4].artifactVersion='v2';
      const b=boot();
      return b.checked.size===10 && b.key===cuts[3].key && !b.checked.has('cuts/4x');
    """))
    require("跨用户、跨文件与禁用存储", pure("memory", """
      const d={project_id:2,episode_id:3,shot_id:4,setting:{revision:5}};
      const j={job_id:8,media_index:0,artifact_version:'v'};
      const x=lib.shotDraft(999,d,j);
      x.write('独立');
      if(lib.shotDraft(998,d,j).read() || lib.shotDraft(999,d,{...j,media_index:1}).read())return false;
      const save=Storage.prototype.setItem;
      try {
        Storage.prototype.setItem=()=>{throw new DOMException('拒绝','QuotaExceededError')};
        return x.write('最新')===false && x.read()==='最新';
      }finally{Storage.prototype.setItem=save;x.write(null)}
    """))
    require("缺分母与重复计量", pure("metrics", """
      const row={shot_id:1,capability:'video',source:'job',basis:'known',outcome:'used',job_id:2};
      const empty=lib.videoMetrics({rows:[]}), known=lib.videoMetrics({adoption_known:true,
        rows:[row,{...row,basis:'duplicate'},{...row,job_id:1,outcome:'failed'}]});
      return empty.first==='—' && empty.average==='—' && known.attempts===2 && known.first.startsWith('0/1')
        && known.adopted.startsWith('1/1');
    """))
    click("[data-continuity]")
    wait("loaded()", "分镜两侧实帧")
    click("[data-ct-seen]")
    wait("loaded() && q('#ct-pair').selectedIndex===1", "保存下一组")
    reload("button[data-continuity]")
    click("[data-continuity]")
    wait("loaded()", "刷新后重新取帧")
    require("刷新续接下一组", c.eval("q('#ct-pair').selectedIndex===1 && q('#ct-status').textContent.includes('1 / 2')"))
    click("[data-ct-close]")

    def compose():
        comp = bc.api(f"/api/projects/{pid}/compositions", token, "POST", {"episode_id": eid, "fps": 24})
        assert worker.run_once("room4") == comp["job_id"]
        data = bc.api(f"/api/compositions/{comp['id']}", token)
        assert data["status"] == "succeeded", data.get("error_message")
        return comp["id"]

    first = compose()
    for color in ["orange", "pink", "purple"]:
        _make_approved_video(pid, eid, shots[1], bc.mc._admin_id(), color, seconds=2)
    second = compose()
    assert second != first
    def evidence():
        record = bc.api(f"/api/compositions/{second}", token)
        review = bc.api(f"/api/jobs/{record['job_id']}/review", token)
        return [record["sha256"], review["base_version"], review["signatures"], review["whole_approved"],
                [r["id"] for r in bc.api(f"/api/jobs?project_id={pid}&episode_id={eid}&limit=50", token)]]

    current = bc.api(f"/api/compositions/{second}",token)
    review_path = f"/api/jobs/{current['job_id']}"
    file = bc.api(review_path + "/review",token)
    for start, note in [(250,"检查近景"),(251,"紧邻标注")]:
        bc.api(review_path + "/review-issues", token, "POST", {
            "artifact_index": file["media_index"], "base_version": file["base_version"],
            "start_ms": start, "x": .3, "y": .4, "note": note,
        })
    before_playback = evidence()
    go(f"composition/0/a{second}")
    click(".r4-film summary")
    wait("qa('[data-time-index]').length>=3 && q('.cp-video')?.readyState>=1", "只读时间线")
    click("[data-time-index='1']")
    wait("!q('.cp-video').seeking && q('.cp-video').paused && q('.cp-video').currentTime>0", "定位第二镜")
    require("叠化双层", c.eval("q('[data-time-index=\"0\"]').offsetTop!==q('[data-time-index=\"1\"]').offsetTop"))
    click("[data-peek]")
    wait("q('[data-still] img')?.naturalWidth>0 && q('[data-still] img').alt.includes('第 2 镜')", "冻结版中帧")
    wait("qa('[data-kind=issue].r4-seg').length===2", "两个相邻画面问题")
    require("毫秒相邻批注可分别点击",c.eval("""(() => {
        const [a,b]=qa('.r4-seg[data-kind=issue]');
        return a.offsetTop!==b.offsetTop && a.offsetWidth>=32 && b.offsetWidth>=32;
    })()"""))
    real_click(".r4-seg[data-kind=issue]")
    wait("q('.r4-film output').value.includes('检查近景') && !q('.cp-video').seeking", "问题轨按时间定位")
    c.eval("window.staleReview=true")
    click(".r4-film [data-read]")
    wait("!q('.r4-film [data-read]').disabled", "问题更新结束")
    require("版本失效清除旧位置与批注",c.eval("""!q('.r4-seg[data-kind=issue]') &&
      !q('.r4-film output').value.includes('检查近景') && q('.r4-film [role=status]').textContent.includes('版本已变')"""))
    c.eval("window.staleReview=false")
    click(".r4-film [data-read]")
    wait("qa('.r4-seg[data-kind=issue]').length===2", "问题轨重试")
    bc.api(review_path + "/review-issues", token, "POST", {
        "artifact_index": file["media_index"], "base_version": file["base_version"],
        "start_ms": 300, "x": .3, "y": .4, "note": "变焦复核",
    })
    c.eval("""window.setFilmZoom=value=>{
        const slider=q('.r4-film input[type=range]');
        slider.value=value;
        slider.dispatchEvent(new Event('input',{bubbles:true}));
    }; setFilmZoom(16)""")
    click(".r4-film [data-read]")
    wait("qa('.r4-seg[data-kind=issue]').length===3", "放大后加载三条批注")
    c.eval("window.issueButtons=qa('.r4-seg[data-kind=issue]')")
    require("放大后分开的批注共用一行", c.eval("issueButtons[0].offsetTop===issueButtons[2].offsetTop"))
    real_click('.r4-seg[data-kind=issue][title*="变焦复核"]')
    wait("q('.r4-film output').value.includes('变焦复核') && !q('.cp-video').seeking", "放大后选中第三条")
    c.eval("setFilmZoom(1)")
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
    print("缩小后的批注位置", c.eval("issueButtons.map(b=>[b.offsetLeft,b.offsetTop,b.offsetWidth])"),flush=True)
    require("缩小后批注命中区独立", c.eval("""issueButtons.every(b=>b.isConnected && b.offsetWidth>=32)
        && new Set(issueButtons.map(b=>b.offsetTop)).size===3
        && q('.r4-film output').value.includes('变焦复核')"""))
    for note, seconds in [("检查近景", .25), ("紧邻标注", .251), ("变焦复核", .3)]:
        real_click(f'.r4-seg[data-kind=issue][title*="{note}"]')
        wait(f"q('.r4-film output').value.includes('{note}') && !q('.cp-video').seeking"
             f" && Math.abs(q('.cp-video').currentTime-{seconds})<.0005", "缩小后独立定位"+note)
    bc.capture(c, folder, "批注缩放")
    # 对照栏会压缩时间线。两条相距 50 ms 的批注只有间隔达到 46 px 才能同层。
    c.eval("""window.issueGap=()=>issueButtons[2].getBoundingClientRect().left
        -issueButtons[0].getBoundingClientRect().left; setFilmZoom(4)""")
    wait("(issueButtons[0].offsetTop===issueButtons[2].offsetTop)===(issueGap()>=46)",
         "四倍缩放按实际间距分层")
    print("四倍缩放批注间距", c.eval("issueGap()"), flush=True)
    c.eval("setFilmZoom(6)")
    compact = """issueGap()>=46 && issueButtons[0].offsetTop===issueButtons[2].offsetTop &&
        issueButtons[0].offsetTop!==issueButtons[1].offsetTop"""
    wait(compact, "再次放大恢复紧凑批注")
    bc.viewport(c, 390, 844)
    wait("issueGap()<46 && new Set(issueButtons.map(b=>b.offsetTop)).size===3 && issueButtons.every(b=>b.offsetWidth>=46)",
         "窄屏自动分层")
    print("窄屏批注位置", c.eval("issueButtons.map(b=>[b.offsetLeft,b.offsetTop,b.offsetWidth])"),flush=True)
    bc.viewport(c, 1440, 960)
    wait(compact, "宽屏恢复原分层")
    c.eval("setFilmZoom(1)")
    click("[data-diff]")
    wait("q('[data-walk]')?.options.length===3", "单镜换片的两处切点")
    real_click("[data-single]")
    wait("!q('.cp-video').paused", "播放变化区间")
    area = c.eval("""(() => {
        const v=q('.cp-video'), r=v.getBoundingClientRect();
        return [r.top,r.bottom,innerHeight,document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===v];
    })()""")
    print("播放器范围",area,flush=True)
    require("区间开始时画面可见",area[0]>=0 and area[1]<=area[2] and area[3])
    wait("q('.cp-video').paused", "区间结束")
    print("播放前后记录", c.eval("[changes,q('[data-walk]').selectedIndex,q('.cp-video').currentTime,q('[data-walk]').options[0].text]"),flush=True)
    reads = c.eval("comparisons")
    assert [f"/api/compositions/{first}/compare", {"other_id": second}] in reads, reads
    assert all(r in [[f"/api/compositions/{second}/compare", {}],
                     [f"/api/compositions/{first}/compare", {"other_id": second}]] for r in reads), reads
    assert before_playback == evidence(), "合成摘要、审核结果或作业清单发生变化"
    require("准确停在首个切点的复核区间终点", c.eval("Math.abs(q('.cp-video').currentTime-2.15)<.02"))
    require("播放不签字", c.eval("!changes.length && q('[data-walk]').selectedIndex===0 && !q('[data-walk]').options[0].text.includes('✓')"))
    click("[data-done]")
    require("逐项确认", c.eval("q('[data-walk]').selectedIndex===1 && q('[data-walk]').options[0].text.includes('✓')"))
    bc.capture(c, folder, "变化切点")

    go("production")
    click("[data-director]")
    wait("qa('[data-reel]').length===3", "导演台分镜")
    click("[data-meters] summary")
    wait("!!q('[data-meters] .r4-metrics')", "分集计量")
    for width, height in [(2560, 1440), (1280, 800), (820, 1180), (390, 844)]:
        bc.viewport(c, width, height)
        wait("q('.room4').scrollWidth<=q('.room4').clientWidth+1", "导演台边界")
        bc.capture(c, folder, f"导演台-{width}")
    press(c, "Escape")
    bc.viewport(c, 1440, 960)
    c.eval("dispatchEvent(new Event('app:command'))")
    wait("document.activeElement===q('#palette-input')", "打开命令")
    c.cmd("Input.insertText", text="季遥")
    wait("qa('#palette-list .pal-item').some(el=>el.innerText.includes('第 2 镜'))", "按角色找镜")
    c.eval("qa('#palette-list .pal-item').find(el=>el.innerText.includes('第 2 镜')).click()")
    wait(f"q('[data-jump=\"{shots[1]}\"]')?.getAttribute('aria-current')==='step'", "落在所属镜头")
    click("[data-wall]")
    wait("qa('.r4-grid video').length===4 && qa('.r4-grid video').every(v=>v.readyState>=1)", "四窗可用")
    click("[data-blind]")
    require("盲看不露来源", c.eval("qa('.r4-info').length===4 && qa('.r4-info').every(el=>!el.textContent) && !visible(q('.r4-grid [data-view]'))"))
    wait("qa('.r4-grid video').length===4 && qa('.r4-grid video').every(v=>v.readyState>=2 && !v.seeking && !v.error)", "重排后实帧")
    c.eval("""window.wallEvents=[];
      for(const [index,v] of qa('.r4-grid video').entries()){
        for(const type of ['play','playing','seeking','pause','waiting','error','ended']){
          v.addEventListener(type,()=>wallEvents.push([index,type,v.currentTime,v.readyState,document.hidden]));
        }
      }""")
    real_click(".r4-wall [data-play]")
    try:
        wait("qa('.r4-grid video').length===4 && qa('.r4-grid video').every(v=>!v.paused && v.currentTime>.15 && v.muted)", "四窗静音同步")
        require("四窗逐个实播", c.eval("new Set(wallEvents.filter(e=>e[1]==='playing'&&!e[4]).map(e=>e[0])).size===4"))
    finally:
        print("四窗播放证据", c.eval("wallEvents.slice(-30)"),flush=True)
    real_click(".r4-wall [data-play]")
    require("同停且无生产写入", c.eval("qa('.r4-grid video').every(v=>v.paused) && !changes.length"))
    bc.capture(c, folder, "选片墙")
    # 再明确切到另一个实际标签，后台保护不能被前台点击准备所掩盖。
    real_click(".r4-wall [data-play]")
    wait("qa('.r4-grid video').length===4 && qa('.r4-grid video').every(v=>!v.paused && v.muted)", "重新同步播放")
    target = c.cmd("Target.createTarget", url="about:blank", background=False)["targetId"]
    try:
        c.cmd("Target.activateTarget",targetId=target)
        wait("document.hidden && qa('.r4-grid video').every(v=>v.paused)", "四窗切后台全部暂停")
        require("后台退出播放状态", c.eval("q('.r4-wall [data-play]').textContent==='同步播放' && !changes.length"))
    finally:
        c.cmd("Target.closeTarget",targetId=target)
        c.cmd("Page.bringToFront")
    wait("!document.hidden && document.hasFocus()", "实际回前台")
    require("切回前台仍然暂停", c.eval("qa('.r4-grid video').every(v=>v.paused) && !changes.length"))
    click(".r4-wall [data-blind]")
    c.eval("""window.changeWallSelect=(selector,value)=>{
        const select=q('.r4-wall '+selector);
        select.value=value;
        select.dispatchEvent(new Event('change',{bubbles:true}));
    };
    window.ratedSrc=q('.r4-grid video').src;
    changeWallSelect('.r4-grid article select','首选');
    changeWallSelect('[data-filter]','首选')""")
    wait("qa('.r4-grid video').length===1 && q('.r4-grid video').src===ratedSrc"
         " && q('.r4-grid video').readyState>=2", "按首选筛出同一份文件")
    c.eval("""window.ratedVideo=q('.r4-grid video');
        changeWallSelect('select[aria-label="A 原因"]','构图')""")
    require("只改原因不重载视频", c.eval("q('.r4-grid video')===ratedVideo && ratedVideo.readyState>=2"))
    c.eval("changeWallSelect('.r4-grid article select','淘汰')")
    print("改标后首选页", c.eval("[q('.r4-wall [data-group]').value,qa('.r4-grid video').length]"),flush=True)
    require("移除不再符合筛选的候选", c.eval("""q('.r4-wall [data-filter]').value==='首选'
        && !q('.r4-grid article') && q('.r4-wall [data-group]').value==='尚无标记'
        && q('.r4-wall [data-play]').disabled && ratedVideo.paused && !ratedVideo.hasAttribute('src')"""))
    require("候选移除后可直接换筛选", c.eval("""document.activeElement===q('.r4-wall [data-filter]')
        || document.activeElement.closest('.fv-pick')?.querySelector('select')===q('.r4-wall [data-filter]')"""))
    c.eval("changeWallSelect('[data-filter]','淘汰')")
    wait("qa('.r4-grid video').length===1 && q('.r4-grid video').src===ratedSrc"
         " && q('.r4-grid video').readyState>=2", "切换筛选找回改标文件")
    require("新分组保留原因且无签审", c.eval("""q('.r4-grid article select').value==='淘汰'
        && q('.r4-grid select[aria-label="A 原因"]').value==='构图' && !changes.length"""))
    bc.capture(c, folder, "选片改标")
    press(c, "Escape")
    wait("!q('dialog[open]')", "关闭选片墙")

    assert evidence() == before_playback, "选片与播放不应改变签审或作业记录"
    rows = desk.seed(token)
    go(f"shot/0/a{rows[0][0]}")
    click("[data-panel=review]")
    wait("visible(q('#sw-review-note'))", "待审意见输入")
    click("[data-screen]")
    c.eval("""const el=q('#sw-review-note');el.value='只在本标签页';el.dispatchEvent(new Event('input'));el.focus()""")
    press(c, "ArrowRight")
    require("输入无提交", c.eval("!changes.length && !comparisons.length"))
    require("输入不换镜", c.eval("document.activeElement===q('#sw-review-note')"))
    reload("#sw-review-note")
    wait("visible(q('#sw-review-note'))", "强制刷新回到待审核版本")
    require("强制刷新恢复意见", c.eval("q('#sw-review-note').value==='只在本标签页'"))
    require("无静默送签", c.eval("!changes.length && !window.__errs.length"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("禁止跳过断言")
    with tempfile.TemporaryDirectory(prefix="fv-room4-") as tmp:
        root = args.frontend
        if args.mutation:
            path, old, new, label = MUTATIONS[args.mutation]
            root = Path(tmp) / "frontend"
            shutil.copytree(args.frontend, root)
            source = root / "js" / path
            text = source.read_text(encoding="utf-8")
            assert text.count(old) == 1, path
            source.write_text(text.replace(old, new), encoding="utf-8")
        with bc.isolated_browser(RECORDER, frontend=root) as (c, token), closing(c.s):
            try:
                run(c, token, args.screenshots)
            except Rejected as exc:
                if not args.mutation or exc.args != (label,):
                    raise
                print("指定断言识别了变异", label)
                return
            if args.mutation:
                raise AssertionError("未识别变异 " + args.mutation)


if __name__ == "__main__":
    main()
