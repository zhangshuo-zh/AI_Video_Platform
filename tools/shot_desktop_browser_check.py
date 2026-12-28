"""桌面连续看片。临时库内建色片和十镜分镜带，检查真实点击、短窗签审和大屏取景。"""

import argparse
import json
import subprocess
import sys

import production_browser_check as bc
import shot_desk_browser_check as desk

MUTATIONS = (
    (
        "#sw-checks:not(.sd-explained) #sd-human > li > .t-desc",
        "#sw-checks.missing #sd-human > li > .t-desc",
        "矮窗签字",
    ),
    ("max(60vh,100dvh - clamp(350px,15vw,530px))", "60vh", "宽屏画面"),
    ("--sd-count:10;", "--sd-count:9;", "宽屏选镜"),
)
RECORDER = (
    bc.SIGN_RECORDER
    + """
window.hit = el => {
  const r=el.getBoundingClientRect();
  const top=el.closest('.topbar')?0:q('.topbar').getBoundingClientRect().bottom-1;
  return r.width>0 && r.height>0 && r.top>=top &&
    r.bottom<=innerHeight+0.1 && r.left>=0 && r.right<=innerWidth &&
    el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
};
window.settled = () => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))));
"""
)
SIZES = [
    (1280, 685, 2),
    (1280, 720, 1),
    (1440, 800, 2),
    (1710, 984, 1),
    (2560, 1320, 2),
    (2560, 1440, 2),
    (5120, 2880, 1),
]


def click(c, selector):
    point = c.eval(f"""(()=>{{
      const e=q({json.dumps(selector)});
      if(!e || e.disabled || !hit(e)) return null;
      const r=e.getBoundingClientRect(); return {{x:r.x+r.width/2,y:r.y+r.height/2}};
    }})()""")
    assert point, selector
    for action in ("mousePressed", "mouseReleased"):
        c.cmd("Input.dispatchMouseEvent", type=action, button="left", clickCount=1, **point)


def setup(c, token):
    shots = desk.seed(token)
    sid, job = shots[0]
    data = bc.api(f"/api/shots/{sid}/workbench", token)
    # 登记未配音的台词，要求第 5 项也必核，同时产生必须保留的自动提醒。
    bc.api(
        f"/api/projects/{data['project_id']}/audio-clips",
        token,
        "POST",
        {
            "episode_id": data["episode_id"],
            "shot_id": shots[1][0],
            "kind": "dialogue",
            "speaker": "听澜",
            "text": "潮声。",
        },
    )
    for i in range(5):
        bc.api(
            f"/api/episodes/{data['episode_id']}/shots",
            token,
            "POST",
            {"summary": f"补镜 {i + 1}", "duration": 2},
        )
    bc.viewport(c, 1280, 685)
    c.cmd("Page.navigate", url=f"{bc.BASE}/#shot/0/a{sid}")
    # 深链首屏要等审核区挂载。wait_for 的脚本异常也可能返回非空字符串，显式要求布尔真。
    assert bc.wait_for(
        c,
        f"""Number(document.querySelector('#sw-review-target')?.dataset.reviewJob)==={job} &&
            document.querySelector('#sw-review-target video')?.readyState>=2""",
    ) is True, "首镜待审版本"
    # shot-desk.css 的短窗清单、选镜带与粗剪工具均依赖桌面精细指针。
    desktop = c.eval("""({
      viewport:[innerWidth,innerHeight],
      pointer:['fine','coarse','none'].find(type=>matchMedia('(pointer:'+type+')').matches),
      hover:matchMedia('(hover:hover)').matches,
      short:matchMedia('(min-width:961px) and (max-height:790px) and (pointer:fine)').matches
    })""")
    print("短窗桌面环境", desktop, flush=True)
    assert desktop["short"], "未匹配桌面短窗媒体查询"
    # 取色片真实帧，通过批量导入使用的缓存路径激活图文分镜带。
    c.eval(
        """(async ([pid,eid,shot,job])=>{
      const {rememberReel}=await import('/js/shot-reel.js');
      const tile=document.createElement('canvas');tile.width=160;tile.height=90;
      tile.getContext('2d').drawImage(q('#sw-review-target video'),0,0,160,90);
      rememberReel(pid,eid,[shot],[{seq:shot.seq,result:{job_id:job,capability:'video'},
        preview:{thumbnail:tile.toDataURL('image/jpeg'),duration:2}}]);
      await document.fonts.ready;
      await settled();
    })("""
        + json.dumps([data["project_id"], data["episode_id"], data["shot_index"][0], job])
        + ")"
    )
    # 有画面不等于选镜带已经可点。仍要求短窗首屏完整命中，不能靠滚动或脚本点击绕过。
    next_button = f'#sw-review-target .sd-rail [data-step=next][data-jump="{shots[1][0]}"]'
    assert bc.wait_for(
        c,
        f"""(()=>{{
          const next=q('{next_button}');
          return !scrollY && !!next && !next.disabled && hit(next);
        }})()""",
    ) is True, c.eval("""(()=>{
      const next=q('[data-step=next]'), r=next?.getBoundingClientRect();
      const cover=r && document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      return {next:next?.dataset.jump,disabled:next?.disabled,rect:r?.toJSON(),
        viewport:[innerWidth,innerHeight,scrollY],cover:cover?.outerHTML.slice(0,160)};
    })()""")
    click(c, next_button)
    assert bc.wait_for(
        c,
        "q('#sw-review-target video')?.readyState>=2 && qa('.sd-illustrated .sd-track button').length===10",
    )
    assert c.eval(
        f"+q('#sw-review-target').dataset.reviewJob==={shots[1][1]} && q('[data-jsign=approved]').disabled"
    )
    c.eval("""window.player=q('#sw-review-target video'); player.currentTime=.45;
      window.note=q('#sw-review-note'); note.value='第二镜校对';note.dispatchEvent(new Event('input'));""")
    assert bc.wait_for(c, "!player.seeking && player.currentTime>.4")
    for i in range(1, 6):
        assert c.eval("q('[data-jsign=approved]').disabled")
        click(c, f"#sd-human li:nth-child({i}) [data-state=pass]")
        assert bc.wait_for(
            c,
            f"qa('#sd-human [data-state=pass].primary').length==={i} && !q('#sw-checks[aria-busy]')",
        )
    assert bc.wait_for(c, "!q('[data-jsign=approved]').disabled")
    return shots[1]


def check(c):
    for width, height, scale in SIZES:
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=scale,
            mobile=False,
        )
        for theme in ("night", "day"):
            for _ in range(3):
                if c.eval("document.documentElement.dataset.theme") == theme:
                    break
                click(c, ".topbar [data-theme-toggle]")
            assert bc.wait_for(c, f"document.documentElement.dataset.theme==='{theme}'")
            c.eval("settled()")
            state = c.eval("""(()=>{
              const rect=player.getBoundingClientRect(), rail=q('.sd-rail').getBoundingClientRect();
              const track=q('.sd-track').getBoundingClientRect();
              return {
                video:Math.round(rect.height),rail:Math.ceil(rail.bottom),
                shots:qa('.sd-track button').filter(e=>{
                  const r=e.getBoundingClientRect();return r.x>=track.x-1 && r.right<=track.right+1 && hit(e)
                }).length
              };
            })()""")
            print(width, height, scale, theme, state, flush=True)
            assert c.eval("qa('.sd-decisions button').every(hit) && hit(note)"), "矮窗签字"
            # 宽屏镜头数减少也会增高片带，先报告直接偏差，再检查各档底边。
            if width >= 2560:
                assert state["video"] >= height * 0.67, "宽屏画面"
                assert state["shots"] == 10, "宽屏选镜"
            assert state["rail"] <= height and state["shots"] >= 7, "矮窗选镜"
            assert c.eval("""player===q('#sw-review-target video') && player.currentTime>.4 &&
              getComputedStyle(player).objectFit==='contain' && hit(player) && !scrollY &&
              note===q('#sw-review-note') && note.value==='第二镜校对' &&
              qa('#sd-human .btn').length===15 && qa('#sd-human .btn, .sd-step, #sd-human .t-dim').every(hit) &&
              hit(q('.sd-checks details .chip.amber')) && hit(q('.sd-checks details li .t-desc')) &&
              hit(q('.sd-track [aria-current]')) && !q('[data-jsign=approved]').disabled &&
              [document.documentElement,q('.sd-inspector'),q('.sd-rail'),q('#sw-checks')]
                .every(e=>e.scrollWidth<=e.clientWidth+1)"""), "控件命中与状态保留"
            if height <= 720:
                assert state["video"] >= 400
                assert c.eval("!visible(q('#sd-human p'))")
                click(c, ".sd-explain")
                assert c.eval(
                    "qa('#sd-human p').every(visible) && q('.sd-explain').ariaExpanded==='true'"
                )
                click(c, ".sd-explain")
            else:
                assert c.eval("qa('#sd-human p').every(visible) && !visible(q('.sd-explain'))")
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def run(frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        sid, job = setup(c, token)
        check(c)
        bc.viewport(c, 1280, 685)
        c.eval("settled()")
        click(c, "[data-jsign=approved]")
        assert bc.wait_for(
            c, "q('.sd-version .chip')?.textContent==='通过' && !q('#sw-review-target')?.inert"
        )
        assert bc.api(f"/api/shots/{sid}/workbench", token)["videos"]["formal_job_id"] == job
        assert c.eval("signBody.note==='第二镜校对' && !scrollY && hit(q('[data-step=next]'))")
        click(c, "[data-panel=preview]")
        assert bc.wait_for(c, "visible(q('#sw-stage-player')) && visible(q('[data-open-cut]'))")
        c.eval("""window.stagePlayer=q('#sw-stage-player');
            window.cutTools=q('.cut-tools'); window.cutButton=q('[data-open-cut]'); cutButton.focus()""")
        for width in (960, 961, 960, 1280):
            bc.viewport(c, width, 840)
            c.eval("settled()")
            assert c.eval("""stagePlayer===q('#sw-stage-player') && cutTools===q('.cut-tools') &&
                qa('.cut-tools').length===1 && document.activeElement===cutButton &&
                cutTools.parentElement.matches(innerWidth>960?'.card':'.wb-spotlight-stage')"""), (
                width
            )
        for width, height in ((1280, 685), (1710, 984), (2560, 1320), (1280, 685)):
            bc.viewport(c, width, height)
            c.eval("settled()")
            assert c.eval("""stagePlayer===q('#sw-stage-player') && !scrollY &&
                document.activeElement===q('[data-open-cut]') && hit(q('[data-open-cut]')) &&
                hit(q('[data-step=next]')) && qa('#sw-panel-preview .card > .cut-tools').length===1"""), (
                width,
                height,
            )
        click(c, "[data-panel=review]")
        assert bc.wait_for(c, "visible(q('[data-jsign=approved]')) && hit(q('[data-step=next]'))")
        click(c, "[data-step=next]")
        assert bc.wait_for(
            c, "q('#sw-review-note')?.value==='' && q('[data-jsign=approved]').disabled"
        )
        print("短窗完成签字并翻镜，正式作业与意见回读通过")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不允许关闭断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    args = parser.parse_args()
    if args.case is not None:
        old, new, reason = MUTATIONS[args.case]
        with bc.mutated_frontend("css/shot-desk.css", old, new) as copy:
            try:
                run(copy)
            except AssertionError as exc:
                assert str(exc) == reason, exc
                print("精确拦截", reason)
            else:
                raise AssertionError("未拦截 " + reason)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-B", __file__, "--case", str(i)], check=True)
        run()
