"""验证项目表单、共用确认框和生成中心。临时库和浏览器，不访问现役项目。"""
import argparse
import json
from pathlib import Path

import production_browser_check as bc

SIZES = [(1440, 900), (1280, 720), (1024, 600), (390, 844), (390, 600), (320, 568), (640, 360)]
RECORDER = bc.FORM_RECORDER + """
localStorage.setItem('gen_page_size', '20');
window.posts = 0; window.moneyReads = 0; window.createMode = 'fail';
const originalFetch = window.fetch;
window.fetch = async (input, init = {}) => {
  const url = new URL(input.url || input, location.href);
  if (url.pathname === '/api/jobs/costs') moneyReads++;
  if (url.pathname === '/api/projects' && init.method === 'POST') {
    posts++;
    if (createMode === 'fail') return new Response('{"detail":"隔离测试失败"}',{status:422});
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  return originalFetch(input, init);
};
"""


def key(c, name, shift=False):
    code = {"Enter": 13, "Escape": 27, "Tab": 9}[name]
    for kind in ("keyDown", "keyUp"):
        c.cmd("Input.dispatchKeyEvent", type=kind, key=name, code=name,
              windowsVirtualKeyCode=code, nativeVirtualKeyCode=code, modifiers=8 if shift else 0,
              text="\r" if kind == "keyDown" and name == "Enter" else "")


def wait(c, condition, label):
    assert bc.wait_for(c, condition, timeout=7), label


def open_project(c, theme="day"):
    c.cmd("Page.addScriptToEvaluateOnNewDocument", source=f"localStorage.setItem('fv.theme','{theme}')")
    bc.mc.go(c, bc.BASE + "/#projects")
    wait(c, "!!q('#btn-new-project')", "项目页就绪")
    assert c.eval("document.documentElement.dataset.theme") == theme


def layout(c, screens):
    for theme in ("day", "night"):
        open_project(c, theme)
        for w, h in SIZES:
            bc.viewport(c, w, h)
            c.eval("q('#btn-new-project').click()")
            wait(c, "document.activeElement === q('#np-name')", "新建首焦点")
            c.eval("new Promise(resolve => setTimeout(resolve,230))")
            data = c.eval("""(() => {
              const box = q('#new-modal'), get = s => box.querySelector(s);
              const b = get('.modal-body'), title = get('.modal-head'), action = get('.modal-actions');
              const rect = el => el.getBoundingClientRect();
              const label = get('.form-grid > label'), pick = get('#np-art-style').nextElementSibling;
              // 「项目资料」和「制作设定」是两张独立网格，带桌面第二列定位的提示在后者。
              const grids = [...box.querySelectorAll('.pc-create > .form-grid')];
              const info = {width: innerWidth, height: innerHeight, top:rect(title).top,
                bottom:rect(action).bottom, label:rect(label).width, overflow:b.scrollWidth-b.clientWidth,
                grids:grids.map(grid=>getComputedStyle(grid).gridTemplateColumns), body:b.clientHeight,
                heading:getComputedStyle(title).fontSize, size:getComputedStyle(label).fontSize,
                button:rect(get('#np-create')).height, pick:pick.scrollWidth-pick.clientWidth,
                lines:pick.scrollHeight-pick.clientHeight, initial:b.scrollTop};
              b.scrollTop=b.scrollHeight;
              info.bottomGap = rect(action).top - rect(get('.pf-hint:last-child')).bottom;
              b.scrollTop=0;
              return info;
            })()""")
            print(theme, w, h, data, flush=True)
            assert len(data["grids"]) == 2, "项目资料与制作设定两组字段"
            if w <= 640:
                assert all(len(cols.split()) == 1 for cols in data["grids"]) and data["label"] > 45, "移动表单单列"
            assert data["width"] == w and data["height"] == h
            assert data["top"] >= -1 and data["bottom"] <= h + 1 and data["body"] > 60, "首尾与滚动区"
            assert max(data["overflow"], data["pick"], data["lines"]) <= 1, "长选项不裁切"
            assert data["bottomGap"] >= -1 and data["initial"] == 0, "表单完整滚动"
            assert data["heading"] == "18px" and data["size"] == "13px", "共用字号"
            assert data["button"] >= (44 if w <= 640 else 36), "触控高度"
            bc.capture(c, screens, f"表单-{theme}-{w}-{h}", 50)
            c.eval("q('#np-art-style').nextElementSibling.focus()")
            c.eval("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            c.eval("q('#np-art-style').nextElementSibling.click()")
            assert c.eval("!!q('.ui-options:not([hidden])')"), "长选项列表"
            key(c, "Escape")
            assert c.eval("!q('#new-modal').hidden && !q('.ui-options:not([hidden])')"), "先关下拉"
            key(c, "Escape")
            wait(c, "q('#new-modal').hidden && document.activeElement === q('#btn-new-project')", "新建回焦")
        assert not c.eval("window.__errs"), c.eval("window.__errs")


def confirmation(c, screens):
    bc.viewport(c, 1280, 720)
    open_project(c)
    c.eval("""(async () => {
      const ui = await import('/js/util.js');
      window.ask = (opts={}) => {
        window.answer = null;
        ui.confirmDanger({title:'模拟确认', body:'没有业务副作用', ...opts}).then(v => window.answer = v);
      };
      window.ui = ui;
    })()""")
    for opts in ({}, {}, {"charge": True, "danger": False}):
        c.eval("q('#btn-new-project').focus();ask(" + json.dumps(opts) + ")")
        wait(c, "document.activeElement === q('[data-d-cancel]')", "确认初始聚焦取消")
        assert c.eval("ui.confirmDanger({title:'重复操作'})") is False
        assert c.eval("q('[data-d-title]').innerText") == "模拟确认"
        if opts:
            bc.capture(c, screens, "费用确认")
        key(c, "Enter")
        wait(c, "answer === false && document.activeElement === q('#btn-new-project')", "回车取消与回焦")
    c.eval("q('#btn-new-project').click(); ask()")
    wait(c, "document.activeElement === q('[data-d-cancel]')", "嵌套取消")
    key(c, "Tab", shift=True)
    assert c.eval("document.activeElement === q('[data-d-ok]')"), "反向 Tab"
    key(c, "Tab")
    assert c.eval("document.activeElement === q('[data-d-cancel]')"), "正向 Tab"
    key(c, "Escape")
    wait(c, "answer === false && document.activeElement === q('#np-name')", "嵌套回焦")
    key(c, "Escape")
    c.eval("""window.d=document.createElement('dialog'); d.innerHTML='<button id="inside">原生</button>';
      document.body.appendChild(d);d.showModal();q('#inside').focus();ask()""")
    wait(c, "!!q('dialog[open] [data-d-ok]')", "原生弹窗挂载")
    key(c, "Escape")
    wait(c, "answer === false && d.open && document.activeElement === q('#inside')", "只关闭顶层")
    c.eval("ask();d.close()")
    wait(c, "answer===false && !q('.ui-confirm:not([hidden])')", "原生离页自动取消")
    c.eval("""d.remove();window.source=document.createElement('section');
      q('#view-root').append(source);ask({scope:source});source.remove()""")
    wait(c, "answer===false && !q('.ui-confirm:not([hidden])')", "发起页面销毁后取消")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("确认框首次、复用、费用、嵌套、Tab 与原生弹窗通过", flush=True)


def form(c, token):
    bc.viewport(c, 390, 600)
    open_project(c)
    c.eval("q('#btn-new-project').click();q('#np-create').click()")
    wait(c, "visible(q('#np-err')) && !posts", "空名拦截")
    c.eval("""q('#np-name').value='保留草稿';q('#np-name').dispatchEvent(
        new KeyboardEvent('keydown',{key:'Enter',bubbles:true,isComposing:true}))""")
    assert c.eval("posts === 0"), "组字回车"
    c.eval("q('#np-create').click()")
    wait(c, "posts === 1 && !q('#np-create').disabled && !q('#np-err').hidden", "模拟保存失败")
    assert c.eval("q('#np-name').value === '保留草稿' && q('#new-modal .modal-body').scrollTop === 0")
    c.eval("""createMode='save';
      q('#np-name').value='长'.repeat(60);q('#np-create').click();q('#np-create').click()""")
    wait(c, "q('#new-modal').hidden && posts === 2", "慢响应只提交一次")
    assert len(bc.api("/api/projects", token)) == 1
    wait(c, "!!q('#proj-rows .row-pick')", "项目入列")
    c.eval("q('#proj-rows .row-pick').click();q('[data-batch=delete]').click()")
    wait(c, "document.activeElement === q('#bd-confirm') && q('#bd-ok').disabled", "批量删除确认词")
    c.eval("q('#bd-confirm').value='错误';q('#bd-confirm').dispatchEvent(new Event('input'))")
    assert c.eval("q('#bd-ok').disabled")
    key(c, "Escape")
    assert len(bc.api("/api/projects", token)) == 1
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("表单校验、组字、草稿、单次提交与删除取消通过", flush=True)



def seed_jobs(token):
    from db import get_conn
    from repositories.jobs import jobs

    pid = bc.api("/api/projects", token, "POST", {"name": "队列测试"})["id"]
    ids = [jobs.create({"project_id": pid, "capability": "image", "kind": "image",
                            "provider_code": "mock", "execution_mode": "local", "model_code": "test"})["id"]
           for _ in range(22)]
    with get_conn() as db:
        db.execute("UPDATE job SET status='succeeded',prompt_snapshot='队列测试' WHERE project_id=?", (pid,))
        db.execute("UPDATE job SET project_id=NULL WHERE id IN (?,?)", ids[:2])
    return pid, ids


def select(c, field, value):
    c.eval(f"""q('#gen-{field}').value={json.dumps(str(value))};
      q('#gen-{field}').dispatchEvent(new Event('change',{{bubbles:true}}))""")


def orphan(c, ids, screens):
    bc.viewport(c, 1280, 720)
    bc.mc.go(c, bc.BASE + "/#generate")
    wait(c, "qa('#gen-rows [data-job]').length===20 && !!q('.gen-pager-info')", "隔离队列首页")
    wait(c, "q('#gen-sse-badge').textContent==='列表实时更新'", "已收到队列快照")
    assert c.eval("""q('#gen-worker').innerText.includes('执行器离线') &&
      q('#gen-worker').innerText.includes('新作业将排队') && !q('#gen-new').disabled"""), "离线仍可提交排队"
    for w in (320, 360, 390):
        bc.viewport(c, w, 740)
        assert c.eval("""(()=>{
          const r=s=>q(s).getBoundingClientRect();
          return document.documentElement.scrollWidth<=innerWidth+1 &&
            r('#gen-worker').right<=r('#gen-sse-badge').left && r('#gen-worker').top<r('#gen-sse-badge').bottom &&
            r('#gen-worker').bottom>r('#gen-sse-badge').top &&
            r('#gen-profiles').top===r('#gen-new').top &&
            r('[data-page-activity]').right<=r('[data-machine-time]').left;
        })()"""), "窄屏状态与提交入口分两排"
    bc.viewport(c, 1280, 720)
    c.eval("window.prevMoney=moneyReads")
    select(c, "project", "__orphan__")
    wait(c, "qa('#gen-rows [data-job]').length===2", "无主作业先筛后分页")
    assert c.eval("qa('#gen-rows [data-job]').map(r=>Number(r.dataset.job))") == ids[:2][::-1]
    assert "第 1 / 1 页 · 本页 2 条无主作业 · 共 2 条" in c.eval("q('.gen-pager-info').innerText")
    assert c.eval("q('#gen-stats').innerText.includes('2 当前匹配')")
    assert c.eval("moneyReads===prevMoney && !q('#gen-cost .cost-tile') && q('#gen-cost').innerText.includes('单条')")
    # 从别的视图回到无主筛选，等到第一帧数据。握手成功或轮询正常都不能证明推流有效。
    c.eval("""(async () => {
      const {renderView} = await import('/js/router.js');
      await renderView('projects');
      await renderView('generate');
    })()""")
    wait(c, """q('#gen-project')?.value === '__orphan__' &&
        q('#gen-sse-badge')?.innerText.includes('列表实时更新') &&
        qa('#gen-rows [data-job]').length === 2""", "返回无主筛选后收到实时快照")
    assert c.eval("qa('#gen-rows [data-job]').map(r=>Number(r.dataset.job))") == ids[:2][::-1]
    print("返回无主筛选后实时推送与作业编号通过", flush=True)
    bc.capture(c, screens, "无主作业-2条")
    select(c, "status", "failed")
    wait(c, "q('#gen-empty').innerText.includes('没有匹配的无主作业') && !q('.gen-pager-info')", "无主空状态")
    select(c, "status", "")
    select(c, "project", "")
    wait(c, "qa('#gen-rows [data-job]').length === 20 && moneyReads>prevMoney", "清除无主筛选")
    c.eval("q('#gen-q').value='队列测试';q('#gen-q').dispatchEvent(new Event('input'))")
    wait(c, "!!q('[data-page=\"2\"]:not(:disabled)')", "搜索翻页")
    c.eval("q('[data-page=\"2\"]').click()")
    wait(c, "q('.gen-pager-info')?.innerText.includes('第 2 / 2 页')", "进入第二页")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("无主作业 2/22、费用范围、清除与翻页通过", flush=True)


def alerts(c, pid, ids, screens):
    c.eval(r"""(async () => {
      const {store} = await import('/js/store.js');
      window.changes = 0;
      const before = window.fetch;
      window.fetch = (input, init = {}) => {
        const path = new URL(input.url || input,location.href).pathname;
        if (/^\/api\/(jobs|worker)(\/|$)/.test(path) && (init.method || 'GET') !== 'GET') changes++;
        return before(input, init);
      };
      window.sample = [
        {code:'queue_stalled', text:'等待超过配置时间'},
        {code:'worker_offline',level:'bad',text:'Worker 离线'},
        {code:'lease_expired',level:'bad',text:'租约过期'},
        {code:'needs_attention', text:'请核对服务商记录'},
        {code:'log_silent', job_id:JOB_ID, text:'没有新日志'},
        {code:'log_silent', job_id:JOB_ID, text:'没有新日志'},
        {code:'run_timeout', job_id:9999999, text:'长时间运行'}
      ];
      window.feed = sample;
      store.readWorker = async () => {
        if (!feed) throw Error('模拟连接中断');
        return {online:true,queue:{queued:123,running:45},alerts:feed};
      };
      q('#gen-refresh').click();
    })()""".replace("JOB_ID", str(ids[-1])))
    wait(c, "qa('#gen-alerts [data-alert-key]').length===6", "六类告警不重复")
    assert c.eval("""q('#gen-stats').innerText.includes('全机等待') &&
        q('[data-alert-key^=worker_offline]').innerText.includes('全机') &&
        q('[data-alert-key^=worker_offline]').innerText.includes('123 条作业正在排队')""")
    bc.capture(c, screens, "告警定位")
    c.eval("q('[data-alert-key^=log_silent] button').click()")
    wait(c, "!!q('#gen-drawer-body .log-block') && !q('#gen-drawer').hidden", "能打开作业日志")
    assert c.eval("q('#gen-drawer-title').innerText") == f"作业 #{ids[-1]}"
    c.eval("q('#gen-drawer-close').click()")
    wait(c, "document.activeElement === q('[data-alert-key^=log_silent] button')", "日志回焦")
    c.eval("q('[data-alert-key^=run_timeout] button').click()")
    wait(c, "!!q('#gen-drawer-body .err')", "作业消失")
    c.eval("q('#gen-drawer-close').click()")
    for name, status in [("queue_stalled", "queued"), ("lease_expired", "starting,running,cancel_requested"),
                         ("needs_attention", "needs_attention")]:
        c.eval(f"q('[data-alert-key^={name}] button').click()")
        wait(c, f"q('#gen-status').value==='{status}' && !q('#gen-q').value && visible(q('[data-return-queue]'))",
             "告警跳转范围")
        c.eval("q('[data-return-queue]').click()")
        wait(c, "q('.gen-pager-info')?.innerText.includes('第 2 / 2 页') && q('#gen-q').value==='队列测试'",
             "还原搜索和页码")
    c.eval("feed=null;q('#gen-refresh').click()")
    wait(c, "!q('.gen-alert') && q('#gen-worker').innerText.includes('失败')", "断线不展示旧动作")
    c.eval("feed=[];q('#gen-refresh').click()")
    wait(c, "!q('.gen-alert') && q('#gen-worker').innerText.includes('在线')", "重连后告警消失")
    select(c, "project", pid)
    c.eval("feed=sample;q('#gen-refresh').click()")
    wait(c, "!!q('#gen-alerts [data-monitor-target]') && !!q('.gen-pager-info')", "再现告警")
    assert c.eval("changes===0"), "未执行作业或 Worker 操作"
    c.eval("q('#gen-alerts [data-monitor-target]').click()")
    wait(c, "visible(q('#mc-queue-origin button')) && !!q('#mc-process-card')", "定位运行监控")
    c.eval("q('#mc-queue-origin button').click()")
    wait(c, f"q('#gen-project')?.value==='{pid}' && q('#gen-q').value==='队列测试'", "监控返回")
    assert c.eval("changes===0"), "未自动重启、核对或重试"
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("六类告警、日志、失效、断线、重连、原筛选与零写入通过", flush=True)
    c.eval("""feed=[{code:'progress_stalled',job_id:JOB_ID,text:'检查编码进度'}];
      q('#gen-refresh').click()""".replace("JOB_ID", str(ids[-1])))
    wait(c, "!!q('[data-alert-key^=progress_stalled] [data-goto-job]')", "停滞可定位")
    assert c.eval("""(async()=>{
      const {progressText} = await import('/js/job-alerts.js');
      return progressText() === '进度未知' &&
        progressText({phase:'encode',value:22,state:'stale'}) === '编码 22 帧 · 进度待检查' &&
        progressText({phase:'download',value:31,state:'recent'}) === '下载 31%';
    })()""")
    c.eval("""feed=[{code:'engine_queue_impact',job_id:JOB_ID,affected_count:2,project_id:PROJECT_ID,
      engine_instance_id:123,text:'两条等待作业'}];q('#gen-refresh').click()"""
           .replace("JOB_ID", str(ids[-1])).replace("PROJECT_ID", str(pid)))
    target = "[data-alert-key^=engine_queue_impact] [data-goto-job]:not([data-show-log])"
    wait(c, f"q('{target}')?.innerText.includes('等待作业')", "引擎待查定位等待作业")
    c.eval(f"q('{target}').click()")
    wait(c, f"!q('#gen-drawer').hidden && q('#gen-drawer-title').innerText==='作业 #{ids[-1]}'",
         "引擎影响指向正确作业")
    c.eval("q('#gen-drawer-close').click()")
    assert c.eval("changes===0")
    print("停滞进度、实例影响和等待作业定位通过", flush=True)


def restricted(c):
    from datetime import datetime, timedelta

    from repositories.users import sessions, users
    from security import new_session_token

    user = users.create("ui_editor", "受限编辑", "!", role_codes=["editor"])
    token, digest = new_session_token()
    sessions.create(digest, user["id"], (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))
    c.cmd("Network.setCookie", name="fv_session", value=token, url=bc.BASE, path="/", httpOnly=True)
    bc.mc.go(c, bc.BASE + "/#generate")
    wait(c, "!!q('#gen-project') && q('#gen-stats').innerText.includes('当前匹配')", "普通编辑可访问队列")
    assert c.eval("!q('#gen-project option[value=__orphan__]') && !q('#gen-rows [data-job]')"), "编辑权限隔离"
    assert c.eval("fetch('/api/jobs?orphan_only=true').then(r=>[r.status,r.headers.has('X-Total-Count')])") == [403, False]
    assert c.eval("""(async()=>{
      const {workerAlerts} = await import('/js/job-alerts.js');
      const rows = workerAlerts([{code:'worker_offline',text:'离线'},{code:'needs_attention',text:'待核对'},
        {code:'log_silent',job_id:42,text:'隐藏作业 #42'}],{readJobs:false,monitor:false}).join('');
      return !rows.includes('<button') && !rows.includes('42') && rows.includes('离线');
    })()"""), "不可访问的告警没有作业号和跳转"
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("独立受限账号与告警权限通过", flush=True)


MUTATIONS = {
    "offline": ("js/views/generate.js", "新作业将排队", "提交后立即执行", "离线仍可提交排队"),
    "orphan": ("js/job-queue-scope.js", "orphan_only: orphan || undefined,", "orphan_only: undefined,", "无主作业先筛后分页"),
    "alert": ("js/job-alerts.js", "['queue_stalled', ['queued',", "['queue_stalled', ['failed',", "告警跳转范围"),
    # 只去掉项目弹窗对桌面第二列提示的覆盖，保留面板自己的单列规则。
    "grid": ("css/ui-dialog.css", ", .ui-dialog .form-grid > p.modal-meta.pf-hint", "", "移动表单单列"),
    "danger": ("js/util.js", "openModal(dangerHost, dangerHost.querySelector('[data-d-cancel]'), returnFocus);",
               "openModal(dangerHost, okBtn, returnFocus);", "确认初始聚焦取消"),
}


def run(only=None, screens=None, frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        if only in (None, "danger"):
            confirmation(c, screens)
        if only in (None, "grid"):
            layout(c, screens)
        if not only:
            form(c, token)
        if only in (None, "orphan", "alert", "queue", "offline"):
            pid, ids = seed_jobs(token)
            orphan(c, ids, screens)
            alerts(c, pid, ids, screens)
            restricted(c)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        path, original, change, failure = MUTATIONS[args.mutation]
        with bc.mutated_frontend(path, original, change) as copy:
            try:
                run(args.mutation, frontend=copy)
            except AssertionError as exc:
                if str(exc) != failure:
                    raise
                print("已拦截", failure)
            else:
                raise AssertionError("未拦截错误页面")
    else:
        run(screens=args.screenshots)
