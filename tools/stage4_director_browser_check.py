"""第四期导演台、偏好、命令搜索。空库、两版静音色片。变异只作用于一次性前端副本。"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import tempfile

import continuity_browser_check as ct
import production_browser_check as bc
from topbar_keyboard_browser_check import key
from operations_browser_check import session


MUTATIONS = {
    "lifecycle": ("director.js", "&& body.isConnected &&", "&&", "命令打开后整页重挂释放计时器"),
    "permission": ("search.js", "store.currentEpisodeId,store.permissions]", "store.currentEpisodeId]",
                   "权限收回后清除旧资产和关联名称"),
    "version": ("director.js", "if (open) open.disabled = true;", "if (open) open.disabled = false;",
                "切版加载时禁用旧版跳转"),
}


RECORDER = ct.RECORDER + r"""
localStorage.setItem('fv.theme', 'night');
window.errors = [];
window.states = [];
for (const evt of ['visibilitychange','pagehide','app:context','app:refresh','hashchange'])
  addEventListener(evt, () => states.push([evt, document.hidden, location.hash, Date.now()]));
addEventListener('error', e => errors.push(String(e.message)));
addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
window.calls = [];
window.writes = [];
window.compares = [];
const nativeFetch = window.fetch;
window.fetch = async (input, init={}) => {
  const url = new URL(input.url || input, location.href);
  const method = (init.method || input.method || 'GET').toUpperCase();
  if (method === 'GET') calls.push(url.pathname + url.search);
  else if (method === 'POST' && /^\/api\/compositions\/\d+\/compare$/.test(url.pathname))
    compares.push([url.pathname, JSON.parse(init.body)]);
  else if (/\/(shots|jobs|review|compositions)(\/|$)/.test(url.pathname)) writes.push(url.pathname);
  const result = await nativeFetch(input, init);
  if (window.delayPath && url.pathname.endsWith(delayPath)) {
    window.delayPath = '';
    await new Promise(done => window.release = done);
  }
  return result;
};
window.timers = new Set();
window.clockListeners = new Set();
const listen = document.addEventListener.bind(document);
const remove = document.removeEventListener.bind(document);
document.addEventListener = (type, fn, opts) => {
  if (type==='visibilitychange' && new Error().stack.includes('/js/studio/metrics.js')) clockListeners.add(fn);
  return listen(type,fn,opts);
};
document.removeEventListener = (type, fn, opts) => {
  if (type==='visibilitychange') clockListeners.delete(fn);
  return remove(type,fn,opts);
};
const interval = window.setInterval;
const clear = window.clearInterval;
window.setInterval = (...args) => {
  const id = interval(...args);
  if (new Error().stack.includes('/js/studio/metrics.js')) timers.add(id);
  return id;
};
window.clearInterval = id => { timers.delete(id); clear(id); };
window.typeIn = (selector, text) => {
  const el = q(selector);
  el.focus();
  el.value = text;
  el.dispatchEvent(new Event('input', {bubbles:true}));
};
window.results = () => qa('.pal-item').map(el => el.textContent);
window.reel = () => qa('[data-reel] b').map(el => el.textContent).join(',');
window.pick = selector => q(selector)?.closest('.fv-pick')?.querySelector('.fv-pick-btn');
"""


class Rejected(AssertionError):
    pass


def check(frontend, screenshots):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token), closing(c.s):
        import worker
        from tests.test_m3_features import _make_approved_video

        pid, eid, shots, jobs, _ = ct.seed(token)

        def film():
            comp = bc.api(f"/api/projects/{pid}/compositions", token, "POST", {"episode_id": eid, "fps": 24})
            assert worker.run_once("director") == comp["job_id"]
            record = bc.api(f"/api/compositions/{comp['id']}", token)
            assert record["status"] == "succeeded", record.get("error_message")
            return comp["id"]

        first = film()
        _make_approved_video(pid, eid, shots[1], bc.mc._admin_id(), "orange", seconds=2)
        second = film()
        assert first != second
        # CDP 的无头页可能被 Chromium 归为后台。明确模拟前台标签，不能改写 document.hidden。
        c.cmd("Page.bringToFront")
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#production")

        def wait(expr):
            assert bc.wait_for(c, f"Boolean({expr})", timeout=10) is True, (
                expr, c.eval("[location.hash,errors,results(),states.slice(-7),document.hidden,document.activeElement?.outerHTML.slice(0,140),q('dialog[open]')?.innerText.slice(-240)]"))

        def verify(label, expr):
            if c.eval(f"Boolean({expr})") is not True:
                print(c.eval("[location.hash,errors,results(),writes,compares,states.slice(-7),timers.size,document.hidden,q('.r4-timer')?.textContent,q('dialog[open]')?.innerText.slice(-220)]"))
                raise Rejected(label)
            print(f"PASS {label}", flush=True)

        def click(sel):
            wait(f"visible(q('{sel}'))")
            c.eval(f"q('{sel}').click()")

        def search(value):
            c.eval(f"typeIn('#palette-input',{json.dumps(value)})")

        def palette():
            key(c, "k", 2)
            wait("document.activeElement === q('#palette-input')")

        def settle():
            c.eval("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")

        wait("visible(q('[data-director]'))")
        c.eval("import('/js/store.js').then(({store})=>{window.s=store;window.full=[...store.permissions]})")
        palette()
        search("导演台")
        c.eval("q('#palette-input').dispatchEvent(new KeyboardEvent('keydown',{"
               "bubbles:true,isComposing:true,key:'Enter'}))")
        verify("输入法确认候选不跳转", "!q('#palette').hidden && !q('.r4-board')")
        key(c, "Enter")
        wait("reel() === '1,2,3'")
        verify("按需读取账本", "timers.size===1 && !calls.some(x=>x.includes('/production-cost'))")
        c.eval("window.before=q('[data-director]'); dispatchEvent(new Event('app:refresh'))")
        wait("!before.isConnected && visible(q('[data-director]')) && !q('dialog[open]')")
        verify("命令打开后整页重挂释放计时器", "timers.size===0")

        palette()
        c.eval("calls.length=0; window.delayPath='/assets'")
        search("红伞")
        wait("typeof window.release==='function'")
        search("季遥")
        c.eval("release()")
        wait("results().includes('资产 · 季遥')")
        verify("旧关键词不会覆盖新结果", "results().length===3 && !results().some(x=>x.includes('红伞'))")
        verify("输入复用在途请求", "calls.filter(x=>x.split('?')[0].endsWith('/assets')).length===1")
        c.eval("s.permissions=full.filter(p=>!['asset:read','job:read'].includes(p)); calls.length=0")
        search("红伞")
        wait("results().some(x=>x.includes('红伞落在台阶上'))")
        verify("权限收回后清除旧资产和关联名称",
               "results().length===1 && !calls.some(x=>x.split('?')[0].endsWith('/assets'))"
               f"&& calls.includes('/api/episodes/{eid}/shots') && !calls.some(x=>x.includes('include_jobs'))")
        c.eval("s.permissions=full; dispatchEvent(new Event('app:context'))")
        verify("上下文变化收起旧搜索", "q('#palette').hidden && !results().length")
        palette()
        search(f"#{jobs[0]}")
        wait(f"results().some(x=>x.startsWith('作业 #{jobs[0]} · '))")
        key(c, "Escape")
        click("[data-director]")
        wait("reel() === '1,2,3'")
        c.eval("typeIn('[data-shots] input','第 ２ 镜')")
        verify("空格和全角镜号", "reel()==='2'")
        click(".r4-board [data-refresh]")
        wait("reel()==='2'")
        verify("刷新恢复筛选且仅一只计时器", "timers.size===1 && !!pick('[data-shots] select')")
        c.eval("typeIn('[data-shots] input','季遥')")
        verify("角色筛选关联出镜", "reel()==='1,2'")
        click("[data-meters] summary")
        wait("qa('[data-meters] option').length===2")
        verify("账本默认最新版", f"q('[data-meters] select').value==='{second}'")
        c.eval("pick('[data-meters] select').click()")
        wait("qa('.r4-board .fv-pick-opt').filter(visible).length===2")
        c.eval("qa('.r4-board .fv-pick-opt').find(el=>visible(el)&&el.textContent.includes('V1')).click()")
        wait("q('[data-meters] h3')?.textContent.includes('成片 V1')")
        settle()
        verify("历史版夜间控件保留焦点", "document.activeElement===pick('[data-meters] select')")
        verify("账本版本与签审状态", f"q('[data-meters] select').value==='{first}' && "
               f"calls.some(x=>x.endsWith('/production-cost?composition_id={first}')) && "
               "!q('[data-meters] h3').textContent.includes('已签')")
        # 延迟返回 V2，期间切回 V1。阻断旧跳转，并实测晚到响应不能覆盖当前选择。
        c.eval("window.release=null;window.delayPath='/production-cost'")
        c.eval(f"change('[data-meters] select','{second}')")
        wait("typeof window.release === 'function'")
        verify("切版加载时禁用旧版跳转", "q('[data-film-open]').disabled && !q('[data-meters] h3')")
        c.eval(f"change('[data-meters] select','{first}')")
        wait("q('[data-meters] h3')?.textContent.includes('成片 V1') && !q('[data-film-open]').disabled")
        c.eval("release()")
        settle()
        verify("旧版响应不能覆盖最新选择", f"q('[data-meters] select').value==='{first}'"
               "&& q('[data-meters] h3').textContent.includes('成片 V1')")
        bc.capture(c, screenshots, "director-v1")
        click("[data-film-open]")
        wait(f"location.hash.includes('composition/0/a{first}') && visible(q('.cp-video'))")
        verify("打开指定版本并销毁导演台", "!q('.r4-board') && timers.size===0")
        click("#user-btn")
        click("#user-menu [data-act=prefs]")
        settle()
        verify("个人偏好夜间选择器", "qa('.r4-prefs .fv-pick-btn').filter(visible).length===3")
        c.eval("qa('.r4-prefs input').slice(0,9).forEach(el=>el.click())")
        click(".r4-prefs [data-save]")
        verify("固定入口上限", "q('.r4-prefs [role=status]')?.textContent.includes('八项')")
        click(".r4-prefs [data-reset]")
        c.eval("change('.r4-prefs [name=width]','wide'); change('.r4-prefs [name=density]','compact')")
        click(".r4-prefs input[value=production]")
        bc.viewport(c, 390, 844)
        settle()
        verify("窄屏偏好无横向溢出", "['.r4-prefs','.r4-body'].every(x=>q(x).scrollWidth<=q(x).clientWidth+1)")
        verify("重置清除旧警告", "!q('.r4-prefs [role=status]').textContent")
        bc.capture(c, screenshots, "prefs-mobile")
        click(".r4-prefs [data-save]")
        wait("!q('.r4-prefs')")
        verify("应用宽度与间距", "document.documentElement.dataset.roomWidth==='wide' && "
               "document.documentElement.dataset.roomDensity==='compact'")
        bc.viewport(c, 1440, 900)
        palette()
        search("常用")
        verify("常用固定到首项", "results().length===1 && q('.pal-item').dataset.v==='production'")
        key(c, "Enter")
        wait("visible(q('[data-director]'))")
        palette()
        search("最近")
        # 从导演台打开成片也计入最近访问。返回工作台后应按新到旧排序，同页去重。
        verify("最近入口跟随本项目",
               "qa('.pal-item').map(el=>el.dataset.v).join(',')==='production,composition'")
        key(c, "Escape")
        click("[data-director]")
        wait("reel()==='1,2'")
        click(".r4-board [data-clock] button")
        verify("手动开始后显示暂停入口", "timers.size===2 && !!q('.r4-timer') && !document.hidden")
        key(c, "Escape")
        wait("!q('.r4-board')")
        c.eval("window.previous=q('[data-director]');dispatchEvent(new Event('app:refresh'))")
        wait("!previous.isConnected && visible(q('[data-director]'))")
        verify("同集跨页允许手动计时", "timers.size===1 && !!q('.r4-timer')")
        # 使用同一临时 Chromium 中的第二标签页切到后台，再回前台检查不会偷偷重启。
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=False)
        target = c.cmd("Target.createTarget", url="about:blank", background=False)["targetId"]
        try:
            wait("document.hidden")
            verify("标签转入后台停表", "timers.size===0 && clockListeners.size===0 && !q('.r4-timer')")
        finally:
            c.cmd("Target.closeTarget", targetId=target)
            c.cmd("Page.bringToFront")
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        wait("!document.hidden")
        click("[data-director]")
        verify("回到前台必须手动续计", "!q('.r4-timer') && q('[data-clock] button').textContent==='继续计时'")
        click(".r4-board [data-clock] button")
        verify("手动续计", "timers.size===2 && clockListeners.size===2 && !!q('.r4-timer')")
        verify("切集同步停表", "(()=>{s.currentEpisodeId=null;dispatchEvent(new Event('app:context'));"
               "return timers.size===0&&clockListeners.size===0&&!q('.r4-timer')&&!q('.r4-board')})()")
        assert all(r == [f"/api/compositions/{first}/compare", {}] for r in c.eval("compares"))
        verify("无业务写入或页面错误", "writes.length===0 && errors.length===0 && !window.__errs?.length")

        # 浏览器拒绝本地存储，当前页仍能应用偏好并明确告知未持久化。
        click("#user-btn")
        click("#user-menu [data-act=prefs]")
        click(".r4-prefs [data-reset]")
        c.eval("window.orig=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){"
               "if(k.startsWith('fv:room4:'))throw new DOMException('受限','QuotaExceededError');"
               "return orig.call(this,k,v)}")
        click(".r4-prefs [data-save]")
        verify("存储拒绝时明确仅本页生效", "q('.r4-prefs [role=status]').textContent.includes('仅本次页面')"
               "&&document.documentElement.dataset.roomDensity==='auto'")
        c.eval("Storage.prototype.setItem=orig")
        key(c, "Escape")
        wait("!q('.r4-prefs')")

        member = session("director.member", "viewer")
        me = bc.api("/api/auth/me", member)
        role = next(r for r in bc.api("/api/roles", token) if r["code"] == "viewer")
        limited = ["project:read", "doc:read"]
        bc.api(f"/api/roles/{role['id']}/permissions", token, "PUT", {"permissions": limited})
        assert sorted(bc.api("/api/auth/me", member)["permissions"]) == sorted(limited)
        c.cmd("Network.setCookie", name="fv_session", value=member, url=bc.BASE, path="/", httpOnly=True)
        bc.mc.go(c, bc.BASE + "/#production")
        wait("""document.readyState==='complete' && visible(q('#user-btn')) && q('#gate').hidden &&
          q('#view-root .view.on .empty-t')?.textContent==='还没有项目'""")
        assert c.eval("import('/js/store.js').then(m=>m.store.user?.id)") == me["user"]["id"]
        palette()
        search("导演台")
        verify("无项目不提供导演台", "!results().length && !q('[data-director]')")
        key(c, "Escape")
        project = bc.api("/api/projects", token, "POST",
                         {"name": "受限项目", "member_ids": [me["user"]["id"]]})["id"]
        episode = bc.api(f"/api/projects/{project}/episodes", token, "POST", {"title": "空白分集"})["id"]
        bc.api("/api/context", member, "PUT", {"project_id": project, "episode_id": episode})
        bc.mc.go(c, bc.BASE + "/#production")
        click("[data-director]")
        wait("q('.r4-board [data-shots]')?.textContent.includes('本集尚无分镜')")
        verify("真实受限账号看不到作业或历史账本",
               "!q('[data-meters],[data-edits],[data-go=composition],.r4-board [data-reel]')")
        key(c, "Escape")
        wait("!q('.r4-board')")
        palette()
        c.eval("calls.length=0")
        search("失败")
        wait("calls.some(x=>x.includes('/shots'))&&!q('.r4-results').textContent.includes('搜索本项目')")
        verify("真实受限账号搜索不请求无权限接口", "!calls.some(x=>/\\/(jobs|assets|production-cost)\\b/.test(x))"
               "&&writes.length===0&&errors.length===0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("禁止忽略断言")
    if not args.mutation:
        check(args.frontend, args.screenshots)
        return
    path, old, new, label = MUTATIONS[args.mutation]
    with tempfile.TemporaryDirectory(prefix="fv-director-") as tmp:
        root = Path(tmp) / "frontend"
        shutil.copytree(args.frontend, root)
        source = root / "js" / "studio" / path
        text = source.read_text(encoding="utf-8")
        assert text.count(old) == 1, path
        source.write_text(text.replace(old, new), encoding="utf-8")
        try:
            check(root, args.screenshots)
        except Rejected as exc:
            if exc.args != (label,):
                raise
            print("指定断言识别了变异", label)
        else:
            raise AssertionError("未识别变异 " + args.mutation)


if __name__ == "__main__":
    main()
