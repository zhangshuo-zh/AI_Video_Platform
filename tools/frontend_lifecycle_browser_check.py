"""空库和真实 Chrome。控制接口返回次序，模拟成员写操作、推送与过期，不启动 Worker。"""
import argparse
from pathlib import Path

import production_browser_check as bc

RECORDER = """
localStorage.setItem('fv.theme','night');
window.q = s => document.querySelector(s);
window.all = s => [...document.querySelectorAll(s)];
window.streams = [];
window.EventSource = class extends EventTarget {
  static CLOSED = 2;
  constructor(url) { super(); this.url=url; streams.push(this); }
  close() { this.closed=true; }
  push(id) { this.dispatchEvent(new MessageEvent('snapshot',{data:JSON.stringify({jobs:[id],active_jobs:id})})); }
};
window.wait = ms => new Promise(r=>setTimeout(r,ms));
window.eventually = async test => {
  for(let i=0;i<100;i++){ if(test())return; await wait(30); }
  throw Error(String(test));
};
"""


def run(c, token):
    ids = [bc.api('/api/projects', token, 'POST', {'name': name})['id'] for name in ['甲', '乙']]
    c.cmd('Page.navigate', url=bc.BASE + '/#projects')
    assert bc.wait_for(c, "!!q('[data-more]')"), c.eval("window.__errs")
    c.eval(f"window.projects={ids}")
    c.eval("""(async()=>{
      window.api=(await import('/js/api.js')).api;
      window.route=(await import('/js/router.js')).renderView;
      window.pick=await import('/js/pick.js');
      window.log=[];
    })()""")

    def test(label, code):
        value = c.eval('(async()=>{' + code + '})()')
        bc.check(label, value[0], str(value[1:]))

    test('成员切项目和失败时清空操作', """
      window.openMembers=i=>{
        q('[data-more="'+projects[i]+'"]').click();
        q('#row-menu [data-act="members"]').click();
      };
      window.members=id=>({owner_id:1,members:[],candidates:[{user_id:id,username:'候选'+id}]});
      api.projectMembers=async()=>members(71);
      api.addProjectMember=async(...args)=>{log.push(args);return members(72)};
      openMembers(0);
      await eventually(()=>q('#mem-add').value==='71');
      q('#mem-close').click();
      api.projectMembers=()=>new Promise((resolve,reject)=>window.fail=reject);
      openMembers(1);
      const stale=q('#mem-add').value;
      q('#mem-add-btn').click();
      fail(Error('模拟断网'));
      await eventually(()=>q('#mem-list').innerText.includes('模拟断网'));
      const ok=!stale && !log.length && q('#mem-add-btn').disabled && !q('#mem-transfer').value;
      q('#mem-close').click();
      return [ok,stale,log];
    """)
    test('跨弹窗慢写与连点', """
      log.length=0;
      api.projectMembers=async id=>members(id+80);
      api.addProjectMember=(...args)=>new Promise(resolve=>{log.push(args);window.finish=resolve});
      openMembers(0);
      await eventually(()=>+q('#mem-add').value===projects[0]+80);
      q('#mem-add-btn').click();q('#mem-add-btn').click();
      q('#mem-close').click();openMembers(1);
      await eventually(()=>+q('#mem-add').value===projects[1]+80);
      finish(members(99));await wait(50);
      const value=+q('#mem-add').value;
      q('#mem-close').click();
      return [log.length===1 && log[0][0]===projects[0] && value===projects[1]+80,log,value];
    """)
    test('遮罩关闭立即取消读取，重开不受旧动画影响', """
      const pending=[];
      api.projectMembers=(id,opts)=>new Promise(resolve=>pending.push({resolve,signal:opts?.signal}));
      openMembers(0);q('#mem-modal').click();openMembers(0);
      pending[1].resolve(members(77));pending[0].resolve(members(66));await wait(250);
      const result=[pending[0].signal?.aborted===true && !q('#mem-modal').hidden &&
        q('#mem-add').value==='77',q('#mem-modal').hidden,q('#mem-add').value];
      q('#mem-close').click();
      return result;
    """)
    test('浮层回收与键盘长列表', """
      const host=document.createElement('div');document.body.append(host);
      const start=all('.fv-pick-list').length;
      for(let i=0;i<20;i++){
        host.innerHTML='<select class="ctl"><option>A</option></select>';
        pick.applyPicks(host);
      }
      const sel=host.querySelector('select'),btn=host.querySelector('button');
      for(let i=1;i<200;i++)sel.add(new Option('第'+i,i));
      sel.options[1].hidden=true;sel.options[2].disabled=true;
      await wait(150);btn.click();
      const list=document.getElementById(btn.getAttribute('aria-controls'));
      const first=list.firstElementChild;
      const key=k=>btn.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}));
      key('ArrowDown');
      const skipped=btn.getAttribute('aria-activedescendant')===list.id+'-opt-3';
      for(let i=0;i<15;i++)key('ArrowDown');
      const retained=first===list.firstElementChild;
      key('Enter');
      const selected=sel.selectedIndex;
      btn.click();host.remove();await wait(180);
      const extras=all('.fv-pick-list').length-start;
      return [extras===0 && retained && skipped && selected===18,extras,retained,selected,skipped];
    """)
    test('移回页面与明暗切换后仍有唯一可用下拉', """
      const host=document.createElement('div');document.body.append(host);
      host.innerHTML='<select class="ctl"><option>A</option><option>B</option></select>';
      const sel=host.querySelector('select');
      await wait(120);host.remove();await wait(120);document.body.append(host);
      sel.value='B';await wait(120);
      const root=document.documentElement;
      for(const theme of ['day','night']){
        for(let n=0;n<3 && root.dataset.theme!==theme;n++)q('[data-theme-toggle]').click();
        await wait(100);
        if(root.dataset.theme!==theme || host.querySelectorAll('.fv-pick').length!==Number(theme==='night'))
          return [false,theme];
      }
      const btn=host.querySelector('button');btn.click();
      const list=document.getElementById(btn.getAttribute('aria-controls'));
      const result=[!!list && !list.hidden && btn.textContent.includes('B'),btn.textContent];
      host.remove();await wait(120);
      return result;
    """)
    test('无关文本更新不扫描全页，异步插入可用', """
      const host=document.createElement('div');document.body.append(host);
      const query=document.querySelectorAll;
      let scans=0;
      document.querySelectorAll=function(s){if(s.includes('select.ctl'))scans++;return query.call(this,s)};
      for(let i=0;i<4;i++){host.textContent='更新'+i;await wait(130)}
      host.innerHTML='<select class="ctl"><option>甲</option><option>乙</option></select>';
      await eventually(()=>host.querySelector('.fv-pick-btn'));
      const sel=host.querySelector('select');sel.selectedIndex=1;
      const ok=host.querySelector('button').textContent==='乙';
      delete document.querySelectorAll;host.remove();await wait(150);
      return [!scans && ok,scans,ok];
    """)
    test('模型目录迟到不能覆盖当前缓存', """
      window.shared=await import('/js/views/models/shared.js');
      const orig=api.models;
      const data=await orig();
      api.models=()=>new Promise(resolve=>window.late=()=>resolve({...data,marker:'旧'}));
      const stale=route('models',{sub:0});
      await eventually(()=>window.late);
      api.models=async()=>({...data,marker:'新'});
      await route('models',{sub:0});late();await stale;
      api.models=orig;
      return [shared.cache.catalog.marker==='新',shared.cache.catalog.marker];
    """)
    test('模型读请求并行且降级不重复拉清单', """
      const orig={models:api.models,providers:api.providers,providerManifest:api.providerManifest};
      const data=await orig.models();let calls=0,started=false;
      api.models=()=>new Promise(r=>window.release=()=>r(data));
      api.providers=(...a)=>{started=true;return orig.providers(...a)};
      const page=route('models',{sub:0});
      await eventually(()=>window.release);
      const parallel=started;release();await page;
      api.models=async()=>{throw Error('模拟目录错误')};
      api.providerManifest=(...a)=>{calls++;return orig.providerManifest(...a)};
      await route('models',{sub:0});
      const degraded=q('#mc-add')?.disabled && !q('.mh-jump') &&
        q('[data-mh-retry]')?.closest('[role=status]')?.innerText.includes('模型目录') &&
        shared.cache.stats.registered_total==='—';
      Object.assign(api,orig);
      await route('models',{sub:0});
      const restored=q('#mc-add')?.disabled===false && !!q('.mh-jump') &&
        !q('[data-mh-retry]') && shared.cache.stats.registered_total!=='—';
      return [parallel && calls===1 && degraded && restored,parallel,calls,degraded,restored];
    """)
    test('并发配置改值后不能确认旧风险', """
      const calls=[];
      api.setWorkerConcurrency=async body=>{calls.push(body);throw Error('模拟内存溢出风险')};
      await route('models',{sub:3});
      await eventually(()=>q('#mc-conc-global'));
      const change=n=>{
        const el=q('#mc-conc-global');el.value=n;
        el.dispatchEvent(new Event('input',{bubbles:true}));
      };
      change(8);q('#mc-conc-save').click();
      await eventually(()=>q('#mc-conc-force'));
      change(2);const cleared=!q('#mc-conc-force');
      q('#mc-conc-force')?.click();await wait(20);
      const invalidated=cleared && !q('#mc-conc-force') && calls.length===1;
      q('#mc-conc-save').click();await eventually(()=>q('#mc-conc-force'));
      q('#mc-conc-force').click();await wait(20);
      return [invalidated && calls.length===3 && calls[2].global_max===2 &&
        calls[2].acknowledge_risk,calls.map(c=>[c.global_max,c.acknowledge_risk])];
    """)
    test('离开监控后不写入已卸载表单', """
      const writes=[];
      api.setWorkerDaemon=async body=>{writes.push(body);return body};
      await route('models',{sub:3});
      await eventually(()=>q('#mc-daemon-desired'));
      const input=q('#mc-daemon-desired');
      input.value='5';input.dispatchEvent(new Event('input',{bubbles:true}));
      await route('models',{sub:0});await wait(750);
      return [!writes.length,writes];
    """)
    test('用户读取失败可恢复且路由正常提交', """
      const orig=api.users;api.users=async()=>{throw Error('模拟读取错误')};
      let error='';
      try{await route('system-config',{sub:0})}catch(e){error=e.message}
      const visible=q('#view-root').innerText.includes('模拟读取错误');
      api.users=orig;await route('system-config',{sub:0});
      return [!error && visible && !!q('#rm-save'),error,visible];
    """)
    test('智能体旧路线和旧授权不跨目标', """
      await route('agents',{sub:0,param:undefined});
      const options=label=>({route:{ok:true,model:label,needs_cloud_confirm:true},
        approval_choices:[{seconds:86400,label:'24小时'}],default_valid_seconds:86400});
      api.agentPlanOptions=async()=>options('默认');
      q('[data-ag-new]').click();
      await eventually(()=>q('#ag-goal'));
      window.typeGoal=value=>{q('#ag-goal').value=value;q('#ag-goal').dispatchEvent(new Event('input'))};
      const requests=[];
      api.agentPlanOptions=qs=>new Promise(resolve=>requests.push([qs,resolve]));
      typeGoal('第一个目标');await eventually(()=>requests.length===1);
      typeGoal('第二个目标');await eventually(()=>requests.length===2);
      requests[1][1](options('新路线'));await wait(30);
      q('#ag-cloud').click();
      requests[0][1](options('旧路线'));await wait(30);
      const line=q('#ag-route').innerText;
      const confirmed=q('#ag-cloud').checked;
      typeGoal('第三个目标');
      const reset=!q('#ag-cloud').checked;
      let posts=0;
      api.createAgentRun=async()=>{posts++;throw Error('模拟拦截')};
      q('[data-ag-submit]').click();
      await eventually(()=>requests.length===3);
      requests[2][1](options('最终路线'));
      await eventually(()=>q('#ag-route').innerText.includes('最终路线'));
      q('#ag-cloud').click();
      q('[data-ag-submit]').click();await wait(20);
      q('[data-ag-close]').click();
      return [confirmed && line.includes('新路线') && reset && posts===1,line,reset,posts];
    """)
    test('智能体连续输入只读取最后一个目标', """
      let count=0;
      api.agentPlanOptions=async()=>({route:{ok:true,model:String(++count)}});
      q('[data-ag-new]').click();await eventually(()=>q('#ag-goal'));
      count=0;
      for(let i=0;i<10;i++)typeGoal('分析当前剧本'+i);
      await wait(450);
      q('[data-ag-close]').click();
      return [count===1,count];
    """)
    test('批量签字互斥，旧失败不写入其它页', """
      const original=api.jobReviews;
      api.jobReviews=async()=>[{job_id:321,counts:{},signatures:[],artifacts:[],base_version:'v1',capability:'video'}];
      await route('review',{sub:1,param:undefined});
      q('[data-pick="321"]').click();
      await eventually(()=>q('[data-batch=approved]'));
      const pending=[];
      api.jobReviewBatch=body=>new Promise((r,reject)=>pending.push(reject));
      q('[data-batch=approved]').click();q('[data-batch=rejected]').click();
      await route('projects');
      pending.forEach(reject=>reject(Error('模拟签字失败')));
      await wait(50);
      const error=q('#view-root').innerText.includes('模拟签字失败');
      api.jobReviews=original;
      return [pending.length===1 && !error,pending.length,error];
    """)
    test('队列订阅跟随项目，旧推送无效', """
      window.reads=0;const jobs=api.jobs;
      api.jobs=(...args)=>{reads++;return jobs(...args)};
      await route('generate',{param:undefined});
      const el=q('#gen-project');
      const select=id=>{el.value=id;el.dispatchEvent(new Event('change',{bubbles:true}))};
      const old=streams.at(-1);select(projects[0]);select(projects[1]);
      const next=streams.at(-1), label=()=>q('#gen-sse-badge').innerText.trim();
      next.dispatchEvent(new Event('error'));
      old.push(5);
      const ignored=label()==='列表重连中';
      next.push(2);
      const valid=ignored && old.closed && new URL(next.url,location.href).searchParams.get('project_id')===String(projects[1])
        && label()==='列表实时更新';
      select('');await wait(250);
      const active=streams.filter(s=>!s.closed);
      return [valid && active.length===1 && !active[0].url.includes('project_id'),streams.map(s=>s.url)];
    """)
    test('执行器暂停与列表推送、读取独立', """
      const {store}=await import('/js/store.js');
      const stream=streams.at(-1), realRead=store.readWorker, jobs=api.jobs;
      const feed=()=>q('#gen-sse-badge').innerText, worker=()=>q('#gen-worker').innerText;
      const update=()=>q('#gen-refresh').click();
      try {
        store.readWorker=async()=>({online:true,queue:{queued:8,running:1},concurrency:{effective:{global:0}}});
        stream.push(9);update();
        await eventually(()=>worker().includes('在线') && q('[data-page-activity]'));
        const paused=worker().includes('暂停领取') && feed()==='列表实时更新'
          && q('[data-page-activity]').innerText.includes('活跃 0');
        stream.dispatchEvent(new Event('error'));
        const retrying=feed()==='列表重连中' && worker().includes('暂停领取');
        api.jobs=async()=>{throw Error('模拟列表失败')};
        update();await eventually(()=>q('[data-retry-load]'));
        stream.push(9);
        const failed=feed()==='列表读取失败' && !q('[data-page-activity]') && !q('[data-page-costs]')
          && q('#gen-stats .gen-stat:nth-child(3) b').innerText==='—';
        api.jobs=jobs;
        q('[data-retry-load]').click();
        await eventually(()=>q('[data-page-activity]'));
        return [paused && retrying && failed && feed()==='列表实时更新',paused,retrying,failed,feed()];
      } finally { store.readWorker=realRead;api.jobs=jobs; }
    """)
    test('登录过期停止队列与旧刷新', """
      const before=reads;
      window.dispatchEvent(new CustomEvent('app:unauthorized'));
      window.dispatchEvent(new CustomEvent('app:refresh'));
      document.dispatchEvent(new Event('visibilitychange'));
      await wait(350);
      const active=streams.filter(s=>!s.closed).length;
      return [!q('#gate').hidden && !active && reads===before,active,reads-before];
    """)
    test('原账号重登后恢复当前队列且只订阅一次', """
      api.login=()=>api.me();
      q('#gate-user').value='fixture';q('#gate-pass').value='fixture';
      q('#gate-submit').click();
      await eventually(()=>q('#gate').hidden && q('#gen-project'));
      await wait(300);
      const active=streams.filter(s=>!s.closed);
      return [active.length===1 && location.hash.startsWith('#generate'),active.length,location.hash];
    """)
    bc.check('无未捕获错误', not c.eval('window.__errs'), str(c.eval('window.__errs')))


MUTATIONS = {
    'feed': ('js/views/generate-live.js', "listFailed ? '列表读取失败' : label", "label",
             '执行器暂停与列表推送、读取独立'),
    'risk': ('js/views/models/monitor.js',
             "      if (el.id.startsWith('mc-conc-')) invalidateRisk(root);", '', '并发配置改值后不能确认旧风险'),
    'members': ('js/views/project-members.js',
                '    if (session !== current) return;\n    session.busy = false;\n    if (ok)',
                '    session.busy = false;\n    if (ok)', '跨弹窗慢写与连点'),
    'picks': ('js/pick.js', '        control.list.remove();', '', '浮层回收与键盘长列表'),
    'confirmation': ('js/views/agent-editor.js', '    cloud.checked = false;', '', '智能体旧路线和旧授权不跨目标'),
}


def check_frontend(frontend):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (browser, session):
        run(browser, session)
    failed = [name for name, ok, _ in bc.results if not ok]
    print(f"{len(bc.results) - len(failed)}/{len(bc.results)} 通过")
    return failed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--frontend', type=Path)
    group.add_argument('--mutate', choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutate:
        path, old, new, expected = MUTATIONS[args.mutate]
        with bc.mutated_frontend(path, old, new) as frontend:
            failed = check_frontend(frontend)
        assert failed == [expected], failed
        print('变异已验红 ·', expected)
    else:
        failed = check_frontend(args.frontend)
        assert not failed, failed
