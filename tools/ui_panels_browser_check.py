"""宽编辑器、审核、抽屉与原生 dialog 的共用样式和短屏验证。"""
import argparse
from pathlib import Path

import production_browser_check as bc
from platform_ui_browser_check import RECORDER, key, wait
from submission_browser_check import SETUP

SET_PANELS = """(async () => {
  const { MODALS } = await import('/js/views/models/shared.js');
  const { shotModalHtml } = await import('/js/views/writing-shot-editor.js');
  const { editDocMetaModal } = await import('/js/views/writing-modals.js');
  const { bindDeliveryQuality } = await import('/js/delivery-quality.js');
  const { openModal } = await import('/js/util.js');
  const host = document.createElement('section');
  document.body.append(host);
  host.innerHTML = '<button data-quality-open>打开检查</button>' + MODALS + shotModalHtml() + editDocMetaModal();
  bindDeliveryQuality(host, { id:23, version:6, job_id:57, episode_seq:2 });
  window.present = sel => {
    const box=q(sel), body=box.querySelector('.modal-body,.drawer-body');
    if(body && !body.childElementCount) body.innerHTML='<p>对照记录</p>'.repeat(60);
    if(box.matches('.drawer')) box.hidden=false;
    else openModal(box, box.querySelector('button:not([disabled])'));
  };
})()"""

LAYOUT = """(sel => {
  const box=q(sel), root=box.querySelector('.modal-box,.drawer-panel,.bd-form');
  const head=root.querySelector('.modal-head,.drawer-head,.ui-panel-head');
  const title=head.querySelector('h2,h3,strong')||head;
  const foot=root.querySelector('.modal-actions,.ui-panel-actions')||head;
  const body=root.querySelector('.modal-body,.drawer-body,.ui-panel-body');
  const wrap=root.getBoundingClientRect(), b=body.getBoundingClientRect();
  const h=head.getBoundingClientRect(), f=foot.getBoundingClientRect();
  const snap=body.scrollTop;
  body.scrollTop=body.scrollHeight;
  const fixed=Math.abs(foot.getBoundingClientRect().top-f.top)<1 && Math.abs(head.getBoundingClientRect().top-h.top)<1;
  const reach=body.scrollHeight-body.clientHeight-body.scrollTop<=2;
  body.scrollTop=snap;
  const fields=[...body.querySelectorAll(':is(.form-grid,.ui-panel-body) :is(input.ctl,select.ctl,.fv-pick-btn)')]
    .filter(el=>el.getClientRects().length && !el.disabled);
  const usable = fields.every(el=>el.getBoundingClientRect().height >= (innerWidth<=640 ? 44 : 36)
    && parseFloat(getComputedStyle(el).fontSize)>=(innerWidth<=640 ? 16 : 14));
  return { usable, title:getComputedStyle(title).fontSize, inside: wrap.left>=-1 && wrap.right<=innerWidth+1 &&
    h.top>=-1 && f.bottom<=innerHeight+1 && b.bottom<=innerHeight+1, fixed, reach,
    height:Math.round(b.height), spill:Math.max(...[head,foot,body].map(x=>x.scrollWidth-x.clientWidth)),
    outer:Math.max(root.scrollHeight-root.clientHeight,box.scrollHeight-box.clientHeight) };
})"""


def check(screens):
    with bc.isolated_browser(RECORDER) as (c, token):
        pid = bc.api("/api/projects", token, "POST", {"name": "弹窗校验"})["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid})
        bc.mc.go(c, bc.BASE + "/#generate")
        wait(c, "!!q('#gen-drawer') && !!q('#job-modal')", "生成中心")
        c.eval(SETUP)
        c.eval(SET_PANELS)
        failures = []
        for theme in ("day", "night"):
            c.eval(f"document.documentElement.dataset.theme='{theme}'")
            for width, height in ((1280, 720), (390, 600), (320, 568), (640, 360)):
                print("开始", theme, width, height, flush=True)
                bc.viewport(c, width, height)
                c.cmd("Page.bringToFront")
                c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
                for sel in ("#dm-modal", "#shot-modal", "#mc-form", "#job-modal", ".dq-dialog", "#gen-drawer", ".bd-dialog"):
                    if sel == ".bd-dialog":
                        c.eval("""(async()=>{
                          const { openBatchDrawDialog } = await import('/js/views/asset-batch-draw.js');
                          await openBatchDrawDialog({projectId:PID});
                        })()""".replace("PID", str(pid)))
                    else:
                        c.eval(f"present('{sel}')")
                    # 只等面板自身的入场动效，避免无关页面动画推迟测量。
                    c.eval("""(async sel=>{const all=q(sel).getAnimations({subtree:true})
                      .filter(a=>a.effect?.getComputedTiming().endTime<500);
                      await Promise.race([Promise.allSettled(all.map(a=>a.finished)),
                        new Promise(resolve=>setTimeout(resolve,550))]);
                      if (!document.hidden) await Promise.race([
                        new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))),
                        new Promise(resolve=>setTimeout(resolve,150))]);
                    })('""" + sel + "')")
                    data = c.eval(f"{LAYOUT}('{sel}')")
                    label = f"{theme}-{width}-{height}-{sel[1:]}"
                    if not data["usable"] or data["title"] != "18px" or not data["inside"] or not data["reach"] or not data["fixed"] or (
                            data["height"] < 48 or data["spill"] > 2 or data["outer"] > 2):
                        print("异常", label, data, flush=True)
                        failures.append(label)
                        if theme == "day":
                            bc.capture(c, screens, "检查-" + label)
                    elif (width == 390 and theme == "night") or (width == 1280 and theme == "day"):
                        bc.capture(c, screens, label)
                    if sel == ".bd-dialog":
                        key(c, "Escape")
                        wait(c, "!q('dialog.bd-dialog')", "原生弹窗退出")
                    else:
                        c.eval(f"q('{sel}').hidden=true")
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        assert c.eval("!trace.created && !trace.draw"), "仅打开，不创建资产"
        assert not failures, failures
        print("两套主题 × 四种视口 × 七类面板，56 组通过，原生弹窗退出无提交")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    check(parser.parse_args().screenshots)
