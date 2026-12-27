"""模块地图计数、跨项目定位、原位返回和滚动策略。只用隔离空库与合成视频。"""
import argparse
import json
import os
import subprocess
import sys
from contextlib import closing, nullcontext

import desktop_workspace_browser_check as film
import production_browser_check as bc

MUTATIONS = {
    "pending": ("js/goto.js", "entry.reviewPending ?? directoryOrigin?.pending", "entry.reviewPending", "待审队列"),
    "history": ("js/views/overview.js", "activeHistory: true", "activeHistory: false", "累计失败"),
    "scroll": ("js/router.js", "window.scrollTo(0, 0);", "void 0;", "跨模块归顶"),
}


def run(pilot=False, mutation=None):
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)),
                      FASTVIDEO_PILOT_DESKTOP_WORKSPACE=str(int(pilot)))
    copy = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext()
    with copy as frontend, bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token), closing(c.s):
        import services
        from db import get_conn
        from repositories.jobs import jobs
        from repositories.projects import projects

        def api(path, payload=None):
            return bc.api('/api/' + path, token, 'POST', payload) if payload is not None else bc.api('/api/' + path, token)

        def check(name, condition):
            if not bc.wait_for(c, '!!(' + condition + ')', timeout=6):
                raise AssertionError(name, c.eval("[location.hash,window.__errs,document.body.innerText.slice(-500)]"))

        def click(selector):
            js = 'q(' + json.dumps(selector) + ')'
            check(selector, js + '?.getClientRects().length')
            c.eval(js + '.click()')

        def nav(module):
            click(f'#nav [data-v="{module}"]')
            check(module, f"document.body.dataset.view==='{module}'")

        first = api('projects', {'name': '同名项目'})['id']
        pid, eid, rows = film.seed(token)
        old = jobs.create({'project_id': pid, 'capability': 'image', 'kind': 'image', 'provider_code': 'mock',
                           'model_code': 'test', 'execution_mode': 'local'})['id']
        with get_conn() as db:
            db.execute("UPDATE project SET name='同名项目' WHERE id=?", (pid,))
            db.execute("UPDATE job SET status='failed',error_code='adapter_unavailable' WHERE id=?", (old,))
        new = jobs.retry(jobs.get(old), None)['id']
        with get_conn() as db:
            db.execute("UPDATE job SET status='succeeded' WHERE id=?", (new,))
        projects.mark_opened(first)
        bc.api('/api/context', token, 'PUT', {'project_id': first, 'episode_id': None})
        assert api('workbench')['counts']['review_artifacts'] == len(rows) == 6
        bc.viewport(c, 1280, 720)
        c.cmd('Page.navigate', url=bc.BASE + '/#review/2')
        check('从动作审批出发', "window.q && document.body.dataset.view==='review' && location.hash==='#review/2'")
        nav('overview')
        target = f'[data-map-task=artifacts][data-map-owner="{pid}"]'
        check('单组同名项目', f"q('{target}')?.innerText.includes('#{pid}') && q('{target}').dataset.mapAmount==='6'")
        click(target)
        check('待审队列', "location.hash.startsWith('#review/1') && q('[data-review-pending]')?.dataset.reviewPending==='6'"
              "&& q('[data-review-pending] strong').innerText.includes('6 条') && !!q('[data-directory-back]')")
        assert api('context')['project_id'] == pid
        c.eval("window.stale=q('[data-review-pending]');window.dispatchEvent(new CustomEvent('app:refresh'))")
        check('同页刷新保留', "!window.stale.isConnected && q('[data-review-pending]')")
        c.eval("history.back()")
        check('浏览器返回', f"document.activeElement===q('{target}')")
        if pilot:
            c.eval("q('details.map-more').open=true")
        click('[data-job-status=failed]')
        check('累计失败', f"""q('#gen-status')?.value==='failed' && q('#gen-project')?.value==='__active__'
            && q('#gen-show-superseded').checked && !!q('[data-job="{old}"]') && qa('#gen-rows [data-job]').length===1""")
        click('[data-directory-back]')
        check('恢复历史入口', "document.activeElement===q('[data-job-status=failed]')")
        bc.viewport(c, 1280, 480)
        nav('production')
        check('长页面', "document.documentElement.scrollHeight>innerHeight+180")
        c.eval("window.scrollTo(0,180)")
        check('可以向下滚动', 'scrollY===180')
        nav('overview')
        check('跨模块归顶', "scrollY===0 && q('#view-root h1').getBoundingClientRect().top>=0")
        c.eval("window.scrollTo(0,112);window.prev=q('.mod-board');window.dispatchEvent(new CustomEvent('app:refresh'))")
        check('刷新不归顶', "!window.prev.isConnected && scrollY===112")

        bc.viewport(c, 1280, 720)
        doc = services.create_document(first, None, "novel", "地图稿", "一句话。", "验收")["row"]["id"]
        c.eval("window.dispatchEvent(new CustomEvent('app:refresh'))")
        document = f'[data-map-task=documents][data-map-owner="{first}"]'
        check('多组', f"q('{document}') && q('{target}')")
        if not pilot:
            bc.viewport(c, 375, 812)
            click('.wb-card[data-go=review]')
            check('展开选择', "document.activeElement.closest('[data-summary-group]') && "
                  "document.documentElement.scrollWidth<=innerWidth")
        click(document)
        check('文档队列', f"""q('[data-open-review="{doc}"]') && q('[data-review-pending]') && location.hash==='#review/0'""")
        click('[data-directory-back]')
        check('返回原分组', f"document.activeElement===q('{document}') && visible(q('{document}'))")
        # 另一位审核者在地图刷新前已处理最后一份，队列不能再展示旧待办。
        gate = api(f'documents/{doc}/review-gate', {})
        api(f'documents/{doc}/review-sign', {'anchor': 'document', 'decision': 'approved',
                                            'note': '', 'base_version': gate['base_version']})
        click(document)
        check('过期待办', "q('[data-review-pending]')?.innerText.includes('队列已更新') && !q('[data-open-review]')")
        click('[data-review-all]')
        check('完整队列', f"""!q('[data-review-pending]') && q('[data-open-review="{doc}"]')""")
        click('[data-directory-back]')
        fallback = '.map-tasks' if pilot else '.wb-card[data-go=review]'
        check('原组消失', f"document.activeElement===q('{fallback}') && !q('{document}')")
        assert not c.eval('window.__errs'), c.eval('window.__errs')
        print('通过', '桌面试点' if pilot else '经典', '单组、多组、同名项目、版本变化、返回、历史失败、滚动')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--mutations', action='store_true')
    parser.add_argument('--case', choices=['classic', 'pilot', *MUTATIONS], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.case:
        # 隔离库路径在后端模块首次导入时绑定，每次服务启动使用独立解释器。
        for case in ['classic', 'pilot', *(MUTATIONS if args.mutations else [])]:
            subprocess.run([sys.executable, __file__, '--case', case], check=True)
    elif args.case in MUTATIONS:
        mutant = MUTATIONS[args.case]
        try:
            run(mutation=mutant)
        except AssertionError as error:
            if error.args[0] != mutant[-1]:
                raise
            print('捕获变异', args.case, error.args[0])
        else:
            raise AssertionError(f'变异未命中 {args.case}')
    else:
        run(pilot=args.case == 'pilot')
