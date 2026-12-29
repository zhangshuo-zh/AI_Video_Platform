"""D0/D1 桌面试点。隔离空库，默认固定夹具，--tide 指定岑听澜交付文件夹。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

import production_browser_check as bc

CUTS = (0, 65, 120, 161, 233, 328, 438)
STILLS = (
    "01-海岸远景",
    "04-低头察觉",
    "03-潮汐盘微光",
    "05-警觉回眸定稿",
    "06-抬手凝阵",
    "06-抬手凝阵复测",
)
NAMES = ("潮落孤影", "风起听潮", "潮盘异动", "逆光回眸", "抬手引潮", "潮阵初现")
TIME = (208 - CUTS[3]) / 24


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str, args)], check=True)


def seed(token, tide=None):
    import jobfiles
    from repositories.jobs import jobs

    def post(url, **data):
        return bc.api(url, token, "POST", data)["id"]

    pid = post(
        "/api/projects",
        name="潮汐异动" if tide else "桌面试点 · 固定夹具",
        art_style="2d",
    )
    eid = post(
        f"/api/projects/{pid}/episodes", title="海岸六镜" if tide else "浏览器验证"
    )
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    result = []
    for i, title in enumerate(NAMES):
        start, end = CUTS[i : i + 2]
        length = (end - start) / 24
        ref = f"shots/{pid}/frame-{i}.png"
        image = bc.mc.TMP / "files" / ref
        image.parent.mkdir(parents=True, exist_ok=True)
        if tide:
            shutil.copyfile(tide / "CK2海岸六镜121104" / (STILLS[i] + ".png"), image)
        else:
            ff("-f", "lavfi", "-i", "color=c=teal:s=320x176", "-frames:v", 1, image)
        sid = post(
            f"/api/episodes/{eid}/shots",
            summary=title,
            duration=length,
            shot_size=["全景", "中景", "特写", "近景", "中景", "远景"][i],
            camera_move=["跟随", "缓推", "固定", "缓推", "横移", "拉远"][i],
            prompt="岑听澜忽然回眸，目光越过肩头。海风向左吹起长发，余晖勾亮脸侧轮廓。"
            if i == 3
            else title,
            aspect="20:11",
            first_frame_image=ref,
        )
        jid = jobs.create(
            {
                "project_id": pid,
                "episode_id": eid,
                "shot_id": sid,
                "capability": "video",
                "kind": "video_local",
                "execution_mode": "local",
                "provider_code": "mock",
                "model_code": "mock-1",
                "adapter_version": "mock",
                "prompt_snapshot": title,
                "params": {},
                "input_refs": [],
                "created_by": bc.mc._admin_id(),
            }
        )["id"]
        assert jobs.claim_next("desktop-test", 60)["id"] == jid
        _, outputs = jobfiles.ensure_dirs(jid)
        path = outputs / f"{jid}.mp4"
        if tide:
            # 测试按原型帧边界切为六个独立产物。时间从各镜首帧算起。
            ff(
                "-i",
                tide / "CK2回眸视频121104/tide-v4.mp4",
                "-vf",
                f"trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS",
                "-af",
                f"atrim=start={start / 24}:end={end / 24},asetpts=PTS-STARTPTS",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                14,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                path,
            )
        else:
            ff(
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=s=320x176:r=24:d={length}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                path,
            )
        jobs.succeed(jid, "desktop-test", "", [jobfiles.relative(path)], 10)
        result.append((sid, jid))
    return pid, eid, result


# 每项变异只改一次性副本，必须命中指定断言。
MUTATIONS = {
    "contrast": (
        "css/app.css",
        "--ink-2:#3c5559;",
        "--ink-2:#eff2ef;",
        "辅助文字对比度",
    ),
    "version": (
        "js/review-media.js",
        "choice.version === (target.base_version || target.artifact_version)",
        "true",
        "拦截失效版本",
    ),
    "time": (
        "js/ui/media-stage.js",
        "const resume = position.time;",
        "const resume = 0;",
        "审核保留时间",
    ),
}

SCRIPT = (
    bc.FORM_RECORDER
    + r"""
localStorage.setItem('fv.theme','day');
localStorage.setItem('fv.sidebar','dock');
window.until=async (predicate,onTimeout,media=false)=>{
  const end=performance.now()+6000;
  while(!predicate()){
    if(performance.now()>end){
      if(onTimeout) onTimeout();
      throw Error(location.hash+' / '+predicate);
    }
    if(!media) {
      await new Promise(requestAnimationFrame);
      continue;
    }
    // 解码完毕和页面绘制不是同一个事件。高负载下两次绘制之间也应能检查就绪状态。
    await new Promise(resolve=>{
      const events=['loadedmetadata','loadeddata','progress','canplay','seeked','error'];
      function wake(){
        cancelAnimationFrame(frame);
        clearTimeout(limit);
        for(const name of events) document.removeEventListener(name,wake,true);
        resolve();
      }
      const frame=requestAnimationFrame(wake);
      const limit=setTimeout(wake,Math.min(80,Math.max(1,end-performance.now())));
      for(const name of events) document.addEventListener(name,wake,true);
    });
  }
};
// 在同一个可见节点上等待可定位、写入一次、确认结束。保留 Safari 单独的元数据起点。
window.mediaFailure=(reason,selector,v,at,start,events=[])=>{
  const ranges=r=>r && Array.from({length:r.length},(_,i)=>[r.start(i),r.end(i)]);
  const state={reason,selector,at,elapsed:performance.now()-start,route:location.hash,
    same:!!v && v.isConnected && q(selector)===v,visible:visible(v),tab:document.visibilityState,
    src:v?.currentSrc,selected:q(selector)?.src,ready:v?.readyState,network:v?.networkState,
    current:v?.currentTime,duration:v?.duration,seeking:v?.seeking,paused:v?.paused,
    error:v?.error?.code,seekable:ranges(v?.seekable),buffered:ranges(v?.buffered),events};
  window.lapMediaFailure=state;
  throw Error('视频定位 '+JSON.stringify(state));
};
window.readyVideo=async (selector,at,minReady)=>{
  window.lapMediaFailure=null;
  const start=performance.now();
  let v;
  const fail=reason=>mediaFailure(reason,selector,v,at,start);
  await until(()=>{
    v=q(selector);
    if(v?.error) fail('媒体读取失败');
    if(!visible(v) || !v.isConnected || v.readyState<minReady || v.seeking ||
       !Number.isFinite(v.duration) || v.duration<=at) return false;
    if(minReady===HTMLMediaElement.HAVE_METADATA) return true;
    for(let i=0;i<v.seekable.length;i++)
      if(v.seekable.start(i)<=at && at<=v.seekable.end(i)) return true;
    return false;
  },()=>fail('未就绪'),true);
  if(performance.now()-start>6000) fail('就绪超时');
  return v;
};
window.seekVideo=async (selector,v,at)=>{
  const start=performance.now(),src=v.src,events=[],controller=new AbortController();
  const fail=reason=>mediaFailure(reason,selector,v,at,start,events);
  const check=()=>{
    if(!v.isConnected || v!==q(selector) || v.src!==src || v.currentSrc!==src) fail('播放器或来源变化');
    if(v.error) fail('媒体异常');
    return !v.seeking && Math.abs(v.currentTime-at)<.042;
  };
  try {
    check();
    if(v.seeking) fail('定位前已有跳转');
    for(const name of ['seeking','seeked','waiting','stalled','emptied','abort','error']){
      v.addEventListener(name,()=>{
        if(events.length<16) events.push([name,Math.round(performance.now()-start),v.currentTime,v.readyState]);
      },{signal:controller.signal});
    }
    v.currentTime=at;
    await until(check,()=>fail('定位超时'),true);
    if(performance.now()-start>6000) fail('定位超时');
  } finally {
    controller.abort();
  }
};
window.geometry=selector=>{
  const v=q(selector), r=v.getBoundingClientRect();
  const scale=Math.min(r.width/v.videoWidth,r.height/v.videoHeight);
  return [v.videoWidth*scale,v.videoHeight*scale].map(Math.round);
};
window.setValue=(sel,value)=>{
  const field=q(sel);field.value=value;field.dispatchEvent(new Event('input',{bubbles:true}));
};
window.ratio=(fg,bg)=>{
  function y(name){
    const color=getComputedStyle(q('.ws')).getPropertyValue(name).trim();
    const hex=color.length===4?[...color.slice(1)].map(x=>x+x).join(''):color.slice(1);
    const rgb=hex.match(/../g).map(v=>parseInt(v,16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
    return .05+.2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2];
  }
  const value=y(fg)/y(bg);
  return +Math.max(value,1/value).toFixed(2);
};
"""
)
# 同一起点和终点。计时涵盖真实路由、接口、媒体解码及 UI 就绪，不含人的读图时间。
LAP = r"""
(async (pilot,sid,jid,at,minReady=2)=>{
  const old='[data-shot-wb="'+sid+'"]', item='.ws-board [data-shot="'+sid+'"]';
  const click=sel=>{const el=q(sel);if(!visible(el))throw Error('找不到控件 '+sel);el.click()};
  const open=(id,index)=>{
    const item=q('.nav-item[data-v="'+id+'"]');
    item.focus();
    item.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));
    const btn=item.closest('.nav-group').querySelectorAll('#module-sheet .nav-sub .sub')[index];
    if(!visible(btn)) throw Error('无法选择'+id);
    btn.dispatchEvent(new MouseEvent('click',{bubbles:true,detail:1}));
  };
  const start=performance.now();
  click(pilot?item:old);
  const desk=pilot?'[data-workspace=shot] video':'#sw-review-target video';
  const player=await readyVideo(desk,at,minReady);
  const deskMeta=performance.now();
  if(pilot)await until(()=>!q('.ws [data-play]').disabled);
  const a=performance.now();
  const initialTime=player.currentTime;
  const src=player.src;
  const shotSize=geometry(desk);
  await seekVideo(desk,player,at);
  const before=performance.now();
  const seekMs=Math.round(before-a);
  if(pilot) click('[data-review]');
  else {
    open('review',1);
    await until(()=>visible(q('[data-open-job="'+jid+'"]')));
    click('[data-open-job="'+jid+'"]');
  }
  const screen=pilot?'[data-workspace=review] video':'#job-review-detail video';
  await until(()=>visible(q(screen)) && q(screen).readyState>=minReady && !q(screen).seeking);
  const reviewMeta=performance.now();
  if(pilot)await until(()=>!q('.ws [data-play]').disabled);
  if(q(screen).src!==src) throw Error('审核选件变化');
  const b=performance.now(), screenSize=geometry(screen), time=q(screen).currentTime;
  if (pilot) click('[data-board]'); else open('writing',2);
  await until(()=>visible(q(pilot?item:old)));
  const end=performance.now();
  return {pilot,shotSize,screenSize,time,initialTime,seekMs,restored:document.activeElement===q(pilot?item:old),
          readyMs:[a-deskMeta,b-reviewMeta].map(Math.round),ms:[a-start,b-before,end-b].map(Math.round)};
})
"""


def contrast(c):
    values = c.eval("""({
        primary:ratio('--accent-fg','--accent'), secondary:ratio('--ink-2','--bg'),
        focus:ratio('--accent','--panel'), body:ratio('--ink','--panel'),
        accent:ratio('--accent','--accent-soft'), selected:ratio('--selected-ink','--selected-bg'),
        warning:ratio('--warn','--panel'),
        error:ratio('--bad','--panel'), boundary:ratio('--line-strong','--panel')
    })""")
    for key, value in values.items():
        assert value >= (3 if key in ("focus", "boundary") else 4.5), (key, value)
    return values


def controls(c, output, stamp):
    """用实际工作区的变量、表单、表格和对话框渲染固定样张，只注入临时页面。"""
    assert c.eval("""(async()=>{
      const ui=await import('/js/util.js');
      const host=document.createElement('section');
      host.className='modal ui-dialog ws-sample'; host.hidden=true;
      host.innerHTML=`<div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="sample-h">
        <div class="modal-head neutral" id="sample-h">桌面控件样张 · 镜头审核</div>
        <div class="modal-body">
          <div class="form-grid"><label for="sample-q">镜头名称</label><input class="ctl" id="sample-q" value="逆光回眸">
            <label for="sample-s">文件版本</label><select id="sample-s" class="ctl"><option>第 4 镜 · 第 1 件</option></select>
          </div>
          <table><thead><tr><th>镜头</th><th>时长</th><th>状态</th></tr></thead>
          <tbody><tr><td>04　逆光回眸</td><td>3.00 秒</td><td><span class="ws-warn">待复核</span></td></tr></tbody></table>
          ${ui.emptyBox('还没有审核记录')}
          ${ui.errorBox('参考图',new Error('文件暂时不可用。'))}
        </div>
        <div class="modal-actions"><button class="btn" disabled>已停用</button><button class="btn">取消</button>
          <button class="btn primary">确认</button></div></div>`;
      q('.ws').append(host);
      ui.openModal(host,q('#sample-q'),q('[data-clock]'));
      return true;
    })()""")
    assert bc.wait_for(c, "document.activeElement===q('#sample-q')") is True
    bc.capture(c, output, stamp + "-controls", delay=350)
    assert c.eval("""(async()=>{
      const ui=await import('/js/util.js'),modal=q('.ws-sample');
      const fits=q('.ws-sample .modal-actions').getBoundingClientRect().bottom<=innerHeight;
      ui.closeModal(modal);modal.remove();
      return fits;
    })()""")


# CSS 像素。Air 取本机 Safari 记录，5K 是逻辑窗口，移动端是含工具栏余量的触摸布局回归。
DESKTOP = ((1280, 720), (1440, 900), (1920, 1080))
APPLE_DESKTOP = ((1710, 984), (2560, 1320))
TOUCH = {
    "ipad-landscape": (1180, 730, 2),
    "ipad-portrait": (820, 1080, 2),
    "ipad-split": (590, 730, 2),
    "iphone-portrait": (402, 750, 3),
    "iphone-landscape": (874, 350, 3),
}


def run(c, ids, output, mutation, devices=False):
    from nav_keyboard_browser_check import press
    from view_density_browser_check import MEASURE

    _p, _e, rows = ids
    sid, jid = rows[3]
    js = c.eval
    click = lambda s: bc.P.click(c, s)

    def wait(expr, label):
        assert bc.wait_for(c, "Boolean(" + expr + ")", timeout=6) is True, (
            label,
            js("[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,140)]"),
        )

    def snap(name):
        bc.capture(c, output, name, delay=175)

    def theme(target):
        for _ in range(3):
            if js("document.documentElement.dataset.theme") == target:
                return
            click(".topbar [data-theme-toggle]")
        assert js("document.documentElement.dataset.theme") == target

    def go():
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        wait("visible(q('[data-desktop-start]'))", "显式入口")

    def board():
        click("[data-desktop-start]")
        wait("qa('.ws-card').length===6", "分镜墙")

    def start():
        click(f'.ws-board [data-shot="{sid}"]')
        wait(
            "visible(q('[data-workspace=shot] video')) && q('.ws video').readyState>=2 && !q('.ws [data-play]').disabled",
            "单镜进入",
        )

    def locate():
        # 时钟只显示百分秒。对同一播放器先监听再触发，保留原来的 6 秒和 1 ms 精度。
        state = js("""(target => new Promise(resolve => {
          const player = q('.ws-stage video'), field = q('.ws-stage [data-time]');
          const started = performance.now(), controller = new AbortController();
          const finish = event => {
            const elapsed = performance.now() - started;
            clearTimeout(limit);
            controller.abort();
            resolve({event, elapsed, same: player === q('.ws-stage video'),
              current: player.currentTime, input: field.valueAsNumber, seeking: player.seeking,
              ready: player.readyState, error: player.error?.code || null});
          };
          const limit = setTimeout(() => finish('timeout'), 6000);
          for (const event of ['seeked', 'error', 'emptied']) {
            player.addEventListener(event, () => finish(event), {signal: controller.signal});
          }
          setValue('.ws-stage [data-time]', target);
          if (!player.seeking && Math.abs(player.currentTime-target)<.001) finish('already');
        }))(""" + str(TIME) + ")")
        assert (
            state["event"] in ("already", "seeked") and state["same"] and not state["error"]
            and not state["seeking"] and state["elapsed"] <= 6000
            and abs(state["current"] - 47 / 24) < .001
        ), ("单镜第 47 帧", state)
        print("第 47 帧", state, flush=True)

    def review():
        click("[data-review]")
        wait(
            "visible(q('[data-workspace=review] video')) && q('.ws video').readyState>=2 && !q('.ws video').seeking && !q('.ws [data-play]').disabled",
            "真实审核入口",
        )
        assert abs(js("q('.ws video').currentTime") - TIME) < 1 / 24, "审核保留时间"

    def back():
        click("[data-board]")
        wait(f"""visible(q('.ws-board [data-shot="{sid}"]'))""", "回分镜墙")

    def layout(tag):
        metrics = js(MEASURE)
        assert (
            not metrics["errors"] and not metrics["under12"] and metrics["spill"] <= 2
        ), metrics
        assert js(
            "qa('.ws-foot button,.ws .ws-transport button,.ws-head button').every(n=>!visible(n)||n.getBoundingClientRect().bottom<=innerHeight+1)"
        ), tag
        if output:
            snap(tag)
        return metrics["spill"]

    bc.viewport(c, 1440, 900)
    c.cmd("Page.bringToFront")
    c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
    go()
    board()
    assert js("ratio('--ink-2','--bg')") >= 4.5, "辅助文字对比度"
    assert js("ratio('--accent','--accent-fg')") >= 4.5
    assert js(
        "q('.ws-card img').complete && q('.ws-card img').naturalWidth>0"
    ) or bc.wait_for(c, "q('.ws-card img').naturalWidth>0")
    js("""setValue('[data-query]','回眸')""")
    assert js("qa('.ws-card').filter(visible).length") == 1
    click("[data-list]")
    start()
    assert js(
        f"location.hash==='#shot/0/a{sid}'&&q('.ws h1').textContent.includes('第 4 镜')"
    )
    locate()
    js("window.original=q('.ws video')")
    theme("night")
    assert js(
        "window.original===q('.ws video')&&Math.abs(original.currentTime-47/24)<.001"
    ), "切主题不重载"
    assert js("ratio('--ink-2','--panel')") >= 4.5
    assert js("ratio('--accent','--accent-fg')") >= 4.5
    assert js("""(()=>{
        const v=q('.ws video'), r=v.getBoundingClientRect(), [w,h]=geometry('.ws video');
        if(r.width-w<6 && r.height-h<6) return false;
        const x=r.left+(r.width-w>=6?1:r.width/2), y=r.top+(r.height-h>=6?1:r.height/2);
        q('.ws-screen').dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:x,clientY:y}));
        return v.paused && Math.abs(v.currentTime-47/24)<.001;
    })()"""), "黑边不能触发播放或定位"
    assert js(
        "!q('.ws-wipe img').hasAttribute('src') && q('.ws-inspect img').src.includes('thumb=true')"
    ), "只读缩略图"
    click("[data-compare]")
    wait("q('.ws-wipe img').naturalWidth>0", "对比加载原图")
    js("setValue('.ws-division input',36)")
    assert js(
        "visible(q('.ws-wipe')) && q('.ws-wipe').style.getPropertyValue('--ws-cut')==='36%'"
    )
    click("[data-compare]")
    review()
    assert js(
        f"location.hash==='#review/1/a{jid}' && original===q('.ws video') && original.isConnected && original.paused"
    )
    click("[data-desk]")
    wait(
        "q('[data-workspace=shot] video')?.readyState>=2 && !q('.ws video').seeking",
        "回制作",
    )
    assert abs(js("q('.ws video').currentTime") - TIME) < 1 / 24, "从审核回制作"
    back()
    assert js("!original.isConnected && !original.hasAttribute('src')"), "离开播放器释放视频"
    assert js(
        f"""q('[data-query]').value==='回眸' && q('.ws-list') && document.activeElement.dataset.shot==='{sid}'"""
    ), "保留筛选、焦点和模式"
    js("history.back()")
    wait("q('[data-workspace=shot] video')?.readyState>=2", "后退")
    js("history.forward()")
    wait("q('.ws-list') && q('[data-query]').value==='回眸'", "前进")
    click("[data-clear]")
    click("[data-grid]")
    print("PASS 选镜、定位、版本、双主题、划像、返回、历史记录", flush=True)
    start()
    click("[data-clock]")
    wait("document.activeElement===q('.ws .modal input')", "定位弹窗初始焦点")
    js("setValue('.ws .modal input','99');q('.ws form').requestSubmit()")
    assert js(
        "q('.ws .modal input').getAttribute('aria-invalid')==='true' && !q('.ws .modal').hidden"
    )
    js(
        """q('.ws .modal input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}))"""
    )
    assert js("!q('.ws .modal').hidden")
    js("setValue('.ws .modal input','1.958');q('.ws form').requestSubmit()")
    wait(
        "q('.ws .modal').hidden && document.activeElement===q('[data-clock]') && Math.abs(q('.ws video').currentTime-1.958)<.002",
        "提交定位后焦点",
    )
    js("q('[data-resize=left]').focus()")
    w = js("q('.ws-left').offsetWidth")
    press(c, "ArrowRight")
    assert js("q('.ws-left').offsetWidth") == w + 8, "键盘调宽"
    x, y = js(
        "(()=>{const r=q('[data-resize=left]').getBoundingClientRect();return [r.left+4,r.top+20]})()"
    )
    for event, delta, buttons in [
        ("mousePressed", 0, 1),
        ("mouseMoved", 32, 1),
        ("mouseReleased", 32, 0),
    ]:
        c.cmd(
            "Input.dispatchMouseEvent",
            type=event,
            x=x + delta,
            y=y,
            button="left",
            buttons=buttons,
            clickCount=1,
        )
    wait(f"q('.ws-left').offsetWidth==={w + 40}", "拖动调宽")
    click("[data-queue]")
    wait(
        "q('#right-dock').classList.contains('open') && getComputedStyle(q('.ws-right')).visibility==='hidden'",
        "队列让位",
    )
    press(c, "Escape")
    wait(
        "document.activeElement===q('[data-queue]') && getComputedStyle(q('.ws-right')).visibility==='visible'",
        "关队列归还焦点",
    )
    click("[data-queue]")
    click("[data-queue]")
    wait("!q('#right-dock').classList.contains('open')", "再次点队列收起")
    bc.viewport(c, 1024, 720)
    wait("!visible(q('.ws-left')) && visible(q('.ws-right'))", "分屏收栏")
    click("[data-panel-toggle=left]")
    wait("visible(q('.ws-left'))", "分屏临时展开")
    bc.viewport(c, 1440, 900)
    wait(f"q('.ws-left').offsetWidth==={w + 40}", "恢复宽度")
    click("[data-restore-panels]")
    assert js("q('.ws-left').offsetWidth") == w
    js("q('[data-focus]').focus()")
    click("[data-focus]")
    assert not js("visible(q('.ws-right'))")
    press(c, "Escape")
    wait("visible(q('.ws-right'))", "退出专注")
    print("PASS 控件、键盘、调宽、队列、分屏、复位、专注", flush=True)
    if not mutation:
        for full in ["shot", "review"]:
            if full == "review":
                review()
            click("[data-full]")
            desk = (
                "#sw-review-target video"
                if full == "shot"
                else "#job-review-detail video"
            )
            wait(
                f"!q('.ws') && q('{desk}')?.readyState>=1 && Math.abs(q('{desk}').currentTime-47/24)<1/24",
                "完整页保留时间 " + full,
            )
            js(
                """(async()=>{await (await import('/js/router.js')).renderView('writing',{sub:2})})()"""
            )
            board()
            start()
            locate()
        print("PASS 完整工作台、审核页文件与时间交接", flush=True)
    back()
    theme("day")

    # 浏览器里的真实 GET 之后仅改一处版本，模拟审核期间文件被替换。
    start()
    js("""(async()=>{
        const {api}=await import('/js/api.js');
        const read=api.jobReview;
        api.jobReview=async(...args)=>{api.jobReview=read;return {...await read(...args),base_version:'changed'}};
    })()""")
    click("[data-review]")
    wait("q('[data-workspace=review]')", "到达审核")
    assert js("!!q('.ws [role=alert]')&&!q('.ws video')&&!q('[data-full]')"), (
        "拦截失效版本"
    )
    back()
    print("PASS 拦截失效版本", flush=True)
    if mutation:
        return
    # 关闭、旧登录响应缺少新字段、无审核权限和跨账号恢复均需有反面检查。
    click("[data-exit]")
    wait("visible(q('[data-desktop-start]'))", "回退至分镜")
    js("""(async()=>{
      window.st=(await import('/js/store.js')).store;
      window.route=(await import('/js/router.js')).renderView;
      window.pilots=st.pilots;st.pilots={};await route('writing',{sub:2});
    })()""")
    assert not js("q('[data-desktop-start]')!==null"), "旧登录响应"
    js("""(async()=>{st.pilots=pilots;window.rights=st.permissions;
      st.permissions=rights.filter(p=>p!=='review:read');await route('writing',{sub:2})})()""")
    board()
    start()
    assert js("!q('[data-review]')"), "无审核权限"
    js(
        """(async()=>{st.permissions=rights;st.pilots={desktop_workspace:false};await route('writing',{sub:2})})()"""
    )
    assert js(
        "!q('[data-workspace]')&&!q('[data-desktop-start]')&&!!q('[data-shot-wb]')"
    ), "开关关闭"
    js("""(async()=>{st.pilots=pilots;await route('writing',{sub:2})})()""")
    board()
    start()
    assert js("""(async()=>{
        const {desktopRoute}=await import('/js/workspace/session.js');
        const id=Number(location.hash.split('/a')[1]);
        const read=who=>desktopRoute(who,'shot',0,id,{fromHash:true});
        return !!read(st) && read({...st,user:{id:st.user.id+1}})===null && read({...st,currentId:st.currentId+1})===null
          && read({...st,currentEpisodeId:st.currentEpisodeId+1})===null;
    })()""")
    js("""window.blockStorage=Object.getOwnPropertyDescriptor(window,'localStorage');
    Object.defineProperty(window,'localStorage',{configurable:true,get(){throw new Error('blocked')}});true""")
    back()
    start()
    click("[data-restore-panels]")
    assert js("q('.ws-left').offsetWidth>0")
    js("Object.defineProperty(window,'localStorage',blockStorage);true")
    back()
    click("[data-exit]")
    wait("visible(q('[data-desktop-start]'))", "退出后可重入")
    print("PASS 权限、未开启、旧响应、禁存储", flush=True)

    results = []
    for width, height in DESKTOP + (APPLE_DESKTOP if devices else ()):
        bc.viewport(c, width, height)
        for mode in ["day", "night"]:
            theme(mode)
            stamp = f"{width}-{mode}"
            js("""(async()=>{await route('writing',{sub:2});window.scrollTo(0,0)})()""")
            if output:
                snap(stamp + "-before-board")
                click(f'[data-shot-wb="{sid}"]')
                wait("q('#sw-review-target video')?.readyState>=2", "旧版镜头")
                js(f"q('#sw-review-target video').currentTime={TIME}")
                wait("!q('#sw-review-target video').seeking", "旧版定位")
                snap(stamp + "-before-shot")
                js(f"""(async()=>{{await route('review',{{sub:1,param:{jid}}})}})()""")
                wait("q('#job-review-detail video')?.readyState>=2", "旧版审核")
                js(f"""q('#job-review-detail video').currentTime={TIME};
                       q('#job-review-detail video').scrollIntoView({{block:'center'}});true""")
                wait("!q('#job-review-detail video').seeking", "旧版审核对照帧")
                snap(stamp + "-before-review")
                js("(async()=>{await route('writing',{sub:2});window.scrollTo(0,0)})()")
                wait("visible(q('[data-desktop-start]'))", "旧版回分镜")

            def lap(pilot, stamp=stamp):
                try:
                    return js(LAP + f"({json.dumps(pilot)},{sid},{jid},{TIME})")
                except RuntimeError as error:
                    # CDP 的异常字符串只保留前 400 字符，单独取回定位事件和媒体范围。
                    state = js("window.lapMediaFailure")
                    if state:
                        raise AssertionError(("视频定位", stamp, pilot, state)) from error
                    raise

            record = {"width": width, "height": height, "theme": mode}
            if output:
                record["warmOld"] = lap(False)
                record["old"] = [lap(False) for _ in range(5)]
            board()
            wait("qa('.ws-card img').every(i=>i.naturalWidth>0)", "真实缩略图")
            layout(stamp + "-board")
            assert js(
                "qa('.ws-card').every(card=>card.getBoundingClientRect().bottom<=innerHeight+1)"
            ), stamp + " 六镜同屏"
            if output:
                record["warmNew"] = lap(True)
            record["new"] = [lap(True) for _ in range(5 if output else 1)]
            assert all(
                row["shotSize"][1] > 250
                and row["screenSize"][1] > 250
                and row["restored"]
                and abs(row["time"] - TIME) < 1 / 24
                for row in record["new"]
            ), record
            start()
            locate()
            layout(stamp + "-shot")
            record["contrast"] = contrast(c)
            if width == 1440:
                if output:
                    controls(c, output, stamp)
                click("[data-compare]")
                wait("q('.ws-wipe img').naturalWidth>0", "参考图")
                snap(stamp + "-compare")
                click("[data-compare]")
                click("[data-clock]")
                wait("document.activeElement===q('.ws input.ctl')", "时间弹窗")
                snap(stamp + "-dialog")
                press(c, "Escape")
                wait("q('.ws .modal').hidden", "关闭弹窗")
            review()
            layout(stamp + "-review")
            assert js("qa('video').length===1 && !q('[data-jsign]')"), "只读且单一声源"
            back()
            click("[data-exit]")
            wait("visible(q('[data-desktop-start]'))", "回退")
            assert not js("window.__errs"), js("window.__errs")
            results.append(record)
            print("PASS", stamp, record["new"][0], flush=True)
            if output:
                (output / "metrics.json").write_text(json.dumps(results, indent=2))
    # 未显式进入的深链继续落在正式编辑器。
    c.cmd("Page.navigate", url=bc.BASE + f"/#shot/a{sid}")
    wait(
        f"visible(q('#sw-review-target[data-review-job=\"{jid}\"] video'))",
        "兼容原有镜头深链",
    )
    assert js("!q('[data-workspace]')")
    print("PASS 深链接、布局、版本交接、正常回退", flush=True)
    if devices:
        touch_layout(c, output, sid, theme, wait, click, snap)


def touch_layout(c, output, sid, theme, wait, click, snap):
    from view_density_browser_check import MEASURE

    rows = []
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    for tag, (w, h, scale) in TOUCH.items():
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=w,
            height=h,
            mobile=True,
            deviceScaleFactor=scale,
        )
        for mode in ("day", "night"):
            theme(mode)
            c.eval("(async()=>{await route('writing',{sub:2});window.scrollTo(0,0)})()")
            wait("visible(q('[data-shot-wb]'))", "触控原入口")

            def read(stage, tag=tag, mode=mode, w=w, h=h, scale=scale):
                report = c.eval(MEASURE)
                assert (
                    not report["errors"]
                    and report["spill"] <= 2
                    and not report["under12"]
                ), (tag, mode, stage, report)
                rows.append(
                    {
                        "name": tag,
                        "theme": mode,
                        "width": w,
                        "height": h,
                        "scale": scale,
                        "stage": stage,
                        "spill": report["spill"],
                        "under12": report["under12"],
                    }
                )
                if output and stage in ("board", "review", "classic"):
                    snap(f"{tag}-{mode}-{stage}")

            enter = c.eval("visible(q('[data-desktop-start]'))")
            assert enter == (tag == "ipad-landscape"), (tag, enter)
            if not enter:
                read("classic")
                continue
            click("[data-desktop-start]")
            wait("qa('.ws-card').length===6", "iPad 横屏试点")
            read("board")
            click(f'.ws-card[data-shot="{sid}"]')
            wait("q('.ws video')?.readyState>=2", "iPad 横屏单镜")
            read("shot")
            click("[data-review]")
            wait("q('[data-workspace=review] video')?.readyState>=2", "iPad 横屏放映室")
            read("review")
            click("[data-exit]")
            wait("visible(q('[data-desktop-start]'))", "iPad 回分镜")
        print("PASS", tag, w, h, flush=True)
    if output:
        (output / "touch.json").write_text(json.dumps(rows, indent=2))


def execute(args, frontend=None):
    os.environ["FASTVIDEO_PILOT_DESKTOP_WORKSPACE"] = "1"
    with bc.isolated_browser(SCRIPT, frontend=frontend) as (c, token):
        ids = seed(token, args.tide)
        run(c, ids, args.screenshots, args.mutation, args.devices)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tide", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument(
        "--devices",
        action="store_true",
        help="追加 Air 与 5K 逻辑窗口、iPad 和 iPhone 触控布局模拟",
    )
    args = parser.parse_args()
    if not args.mutation:
        execute(args)
        return
    path, src, alt, expected = MUTATIONS[args.mutation]
    with bc.mutated_frontend(path, src, alt) as copy:
        try:
            execute(args, copy)
        except AssertionError as exc:
            if str(exc) != expected:
                raise
            print("已拦截", expected)
        else:
            raise AssertionError("未检出变异 " + expected)


if __name__ == "__main__":
    main()
