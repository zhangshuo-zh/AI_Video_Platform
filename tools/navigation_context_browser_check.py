"""隔离空库、真实 HTTP 和 Chrome 验收跨集定位、上下文写回与新项目。"""
from __future__ import annotations

import argparse
import time

import production_browser_check as bc

RECORDER = """
window.q = s => document.querySelector(s);
window.writes = [];
window.loads = [];
window.messages = [];
window.addEventListener("app:toast", e => messages.push(e.detail.text));
"""


def seed(token):
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="四集旧项目", description="", tags=[])
    episodes = [post(f"/api/projects/{pid}/episodes", title=f"集{i}") for i in range(1, 5)]
    shots = []
    for i, episode in enumerate(episodes[:2], start=1):
        shot = post(f"/api/episodes/{episode}/shots", summary=f"镜头{i}")
        _make_approved_video(pid, episode, shot, bc.mc._admin_id(), "blue")
        shots.append(shot)
    return pid, episodes, shots


def run(c, token):
    pid, episodes, shots = seed(token)
    first, second, _, fourth = episodes
    one, two = shots

    def saved(project, episode):
        ctx = bc.api("/api/context", token)
        return (ctx["project_id"], ctx["episode_id"]) == (project, episode)

    def wait(expr):
        assert bc.wait_for(c, expr), (expr, c.eval("[location.hash, writes, loads, window.__errs]"))

    def show(view="review/1", episode=fourth):
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": episode})
        bc.mc.go(c, bc.BASE + "/#" + view)
        wait("!!q('[data-goto-shot]')" if view == "review/1" else "!!q('#btn-new-project')")
        c.eval("""(async () => {
          window.store=(await import('/js/store.js')).store;
          window.go=(await import('/js/goto.js')).gotoEntry;
          window.nav=await import('/js/navstate.js');
          window.edit=await import('/js/edit-session.js');
          window.api=(await import('/js/api.js')).api;
          window.jump=id=>q('[data-goto-shot="'+id+'"]').click();
          const save=api.setContext, read=api.shotWorkbench;
          api.setContext=(p,e)=>{writes.push([p,e]);return save(p,e)};
          api.shotWorkbench=async (...args)=>{
            loads.push(args[0]);
            if (window.delay) await new Promise(r=>setTimeout(r,delay));
            return read(...args);
          };
          return true;
        })()""")

    def check(label, ok):
        state = c.eval("""[location.hash,store.currentId,store.currentEpisodeId,q('#cur-episode').textContent,
            writes,loads,window.__errs]""")
        if not ok:
            print(c.eval("q('#view-root').innerText.slice(0,240)"), flush=True)
        bc.check(label, ok and not state[-1], str(state))

    def at_shot(index):
        shot, episode = shots[index], episodes[index]
        return c.eval(f"""location.hash==='#shot/0/a{shot}' && document.body.dataset.view==='shot'
            && q('#sw-summary')?.value==='镜头{index + 1}' && +q('[data-shot-episode]')?.dataset.shotEpisode==={episode}
            && q('#cur-episode').textContent==='第 {index + 1} 集' && store.currentEpisodeId==={episode}""") and saved(pid, episode)

    for source, delay in ((fourth, 0), (fourth, 300), (first, 300)):
        show(episode=source)
        c.eval(f"window.delay={delay};jump({one})")
        bc.wait_for(c, "!!q('#sw-summary')")
        # 跨过 80ms 刷新防抖期，避免只捕获旧页闪回前的瞬时成功。
        time.sleep(0.2)
        check(f"审核定位镜头，来源集 {source}，延迟 {delay}ms",
              at_shot(0) and c.eval("writes") == ([] if source == first else [[pid, first]]))

    show()
    c.eval(f"""window.guards=0;
        edit.setEditSession({{dirty:()=>true,matches:()=>{{guards++;return false}}}});
        jump({one})""")
    wait("!!q('[data-edit-error]')")
    c.eval("""q('[data-edit-error]').closest('.modal').querySelector('[data-cancel]').click()""")
    time.sleep(0.2)
    check("取消只确认一次，不留目标参数", c.eval("""guards===1 && location.hash==='#review/1'
          && !nav.getParam('shot') && !nav.getShotEntry() && !writes.length && !loads.length""") and saved(pid, fourth))

    show()
    c.eval(f"""api.setContext=async()=>{{throw Error('模拟写回失败')}}; jump({one})""")
    wait("messages.some(m=>m.includes('写回失败'))")
    time.sleep(0.3)
    check("写回失败，仍在来源页且没有读取目标镜头", c.eval(f"""location.hash==='#review/1'
          && !nav.getParam('shot') && !nav.getShotEntry() && !loads.length && store.currentEpisodeId==={fourth}
          && q('#cur-episode').textContent==='第 4 集'""") and saved(pid, fourth))

    show()
    c.eval(f"""window.delay=300;jump({one})""")
    wait("loads.length>0")
    c.eval(f"""jump({two});window.dispatchEvent(new CustomEvent('app:refresh'))""")
    bc.wait_for(c, 'loads.length===2 && !!q("#sw-summary")')
    time.sleep(0.2)
    check("慢请求中再点另一集并刷新，最后一次点击生效", at_shot(1) and c.eval("writes") == [[pid, first], [pid, second]])

    show()
    c.eval(f"""const save=api.setContext;
        api.setContext=(p,e)=>new Promise(resolve=>{{window.release=()=>{{api.setContext=save;resolve(save(p,e))}}}});
        jump({one})""")
    wait("!!window.release")
    c.eval(f"""jump({one});jump({two})""")
    time.sleep(0.2)
    pending = c.eval(f"""!loads.length && store.currentEpisodeId==={fourth} && !nav.getParam('shot')
                        && location.hash==='#review/1'""")
    c.eval("release()")
    bc.wait_for(c, "!!q('#sw-summary')")
    time.sleep(0.2)
    check("写回期间连点，重复目标只写一次，仅加载最终目标",
          pending and at_shot(1) and c.eval("writes") == [[pid, first], [pid, second]] and c.eval("loads") == [two])

    c.eval(f"""q('#ep-pick').click();q('#ep-menu [data-id="{first}"]').click()""")
    wait(f"store.currentEpisodeId==={first} && !store.pendingEpisodeWrite")
    bc.wait_for(c, "!!q('[data-open-shot]')")
    check("顶栏换集时退出旧镜详情", c.eval(f"""!q('#sw-summary') && !nav.getParam('shot') && !nav.getShotEntry()
        && !!q('[data-open-shot="{one}"]') && q('#cur-episode').textContent==='第 1 集'""") and saved(pid, first))

    # 先落到第一集分镜，再让第二集的清单卡在半途。旧表的编辑器仍须按第一集读资产搭配。
    asset = bc.api(f"/api/projects/{pid}/assets", token, "POST", {"kind": "prop", "name": "蓝灯"})
    for episode, name in ((first, "原集搭配甲"), (second, "新集搭配乙")):
        bc.api(f"/api/episodes/{episode}/asset-presets", token, "POST",
               {"name": name, "asset_ids": [asset["id"]], "variant_ids": []})
    c.eval(f"""(async()=>{{
        const {{gotoEntry}}=await import('/js/goto.js');
        return gotoEntry({{module:'writing', sub:2, episode_id:{first}}});
    }})()""")
    wait("!!q('#shot-new')")
    c.eval(f"""(()=>{{
        const shots=api.shots, presets=api.episodeAssetPresets;
        api.shots=(...args)=>new Promise(resolve=>{{window.finishShots=()=>resolve(shots(...args))}});
        api.episodeAssetPresets=e=>{{window.requestedEpisode=e;return presets(e)}};
        q('[data-pick="{second}"]').click();
    }})()""")
    wait("!!window.finishShots")
    c.eval("q('#shot-new').click()")
    wait("!!window.requestedEpisode")
    wait("q('#sm-preset').options.length===2")
    check("切集在途只供核对原集搭配，不开放即将卸载的输入和保存",
          c.eval("""!q('#shot-modal').hidden && q('#shot-modal .modal-body').inert && q('#sm-save').disabled
              && q('#sm-error').textContent.includes('只读') && q('#sm-context').textContent.includes('原集搭配甲')
              && q('#sm-preset').options[1].textContent.includes('原集搭配甲')"""))
    c.eval("finishShots()")
    wait(f"""!!q('[data-pick="{second}"].on')""")
    check("分镜加载期间旧页仍读取原集搭配，完成后切入新集",
          c.eval(f"""requestedEpisode==={first} && store.currentEpisodeId==={second}
              && q('#cur-episode').textContent==='第 2 集' && !!q('[data-edit-shot="{two}"]')""") and saved(pid, second))
    c.eval("q('#shot-new').click()")
    wait("q('#sm-preset').options.length===2")
    check("新集开放编辑且只显示新集搭配",
          c.eval(f"""requestedEpisode==={second} && !q('#shot-modal').hidden && !q('#shot-modal .modal-body').inert
              && !q('#sm-save').disabled && q('#sm-preset').options[1].textContent.includes('新集搭配乙')"""))
    c.eval("q('#sm-cancel').click()")

    show("projects")
    c.eval("""nav.setParam('assets',88);nav.setShotEntry({shotId:99});nav.setJobPrefill({jobId:1});
        q('#btn-new-project').click()""")
    wait("!!q('#np-name') && !q('#np-create').disabled")
    c.eval("""q('#np-name').value='空白新项目';q('#np-create').click()""")
    wait("store.current?.name==='空白新项目'")
    time.sleep(0.4)
    new_pid = c.eval("store.currentId")
    check("创建并选中新项目，清空集和跨页临时参数", c.eval("""store.currentEpisodeId===null && !store.episodes.length
        && q('#cur-name').textContent==='空白新项目' && q('#cur-episode').textContent==='未选集'
        && q('#ep-pick').disabled && !nav.getParam('assets') && !nav.getShotEntry() && !nav.takeJobPrefill()""")
        and saved(new_pid, None))
    c.cmd("Page.reload", ignoreCache=True)
    time.sleep(1)
    wait("!!q('#btn-new-project')")
    c.eval("(async()=>{window.store=(await import('/js/store.js')).store;return true})()")
    check("重载仍在新项目且没有旧集", c.eval(f"""store.currentId==={new_pid} && !store.episodes.length
        && store.currentEpisodeId===null && q('#ep-pick').disabled""") and saved(new_pid, None))

    c.eval(f"""(async () => {{
        const {{api}}=await import('/js/api.js');
        api.setContext=async()=>{{throw Error('模拟切换项目失败')}};
        return store.select({pid});
    }})()""")
    wait("messages.some(m=>m.includes('写回失败'))")
    time.sleep(0.25)
    check("项目写回失败，保留新项目与空集", c.eval(f"""store.currentId==={new_pid} && !store.episodes.length
        && store.currentEpisodeId===null && q('#ep-pick').disabled""") and saved(new_pid, None))


    eid = bc.api(f"/api/projects/{new_pid}/episodes", token, "POST", {"title": "异项目第一集"})["id"]
    sid = bc.api(f"/api/episodes/{eid}/shots", token, "POST", {"summary": "跨项目目标镜"})["id"]
    show()
    cross = f"{{module:'shot',project_id:{new_pid},episode_id:{eid},shot_id:{sid},switchProject:true}}"
    check("普通入口不得隐式切项目", c.eval(f"""!go({{...{cross},switchProject:false}})
        && location.hash==='#review/1' && !writes.length && !loads.length"""))
    c.eval(f"go({cross})")
    wait("q('#sw-summary')?.value==='跨项目目标镜'")
    check("显式切项目与集只写一次，顶栏、内容和深链同属目标项目",
          saved(new_pid, eid) and c.eval("writes") == [[new_pid, eid]]
          and c.eval(f"""store.currentId==={new_pid} && store.currentEpisodeId==={eid}
            && q('#cur-name').textContent==='空白新项目' && location.hash==='#shot/0/a{sid}'"""))

    c.eval(f"""writes.length=loads.length=0;location.hash='#shot/a{one}'""")
    wait("q('#sw-summary')?.value==='镜头1'")
    check("粘贴旧版镜头链接，从其他项目恢复归属，只请求一次镜头",
          at_shot(0) and c.eval("writes") == [[pid, first]] and c.eval("loads") == [one])

    c.eval(f"""writes.length=loads.length=0;
        window.delay=450;location.hash='#shot/0/a{sid}'""")
    wait("loads.length===1")
    c.eval(f"""go({{module:'writing',sub:2,episode_id:{first}}})""")
    wait("!!q('#shot-new')")
    time.sleep(0.55)
    check("慢深链回包不能切走刚选中的分镜表", saved(pid, first)
          and c.eval("location.hash==='#writing/2' && !writes.length && !nav.getParam('shot') && !nav.getShotEntry()"))
    c.eval("""window.delay=0;
        edit.setEditSession({dirty:()=>true,matches:()=>false});
        q('[data-gen-shot]').click()""")
    wait("!!q('[data-edit-error]')")
    c.eval("""go({module:'agents',agentPrefill:{goal:'取消后不应留下'}});
        q('[data-edit-error]').closest('.modal').querySelector('[data-cancel]').click()""")
    time.sleep(0.15)
    check("取消一次拦住连点的两次跳转，生成和巡检都不残留草稿",
          c.eval("""location.hash==='#writing/2' && !nav.takeJobPrefill() && !nav.takeAgentPrefill()
            && !q('[data-edit-error]') && !!q('[data-gen-shot]') && !writes.length"""))

    c.eval(f"""location.hash='#shot/0/a{sid}'""")
    wait("!!q('[data-edit-error]')")
    c.eval("""q('[data-edit-error]').closest('.modal').querySelector('[data-cancel]').click()""")
    wait("location.hash==='#writing/2'")
    check("取消地址栏跨项目深链，恢复原地址且无请求", saved(pid, first)
          and c.eval("!writes.length && loads.length===1 && !!q('[data-gen-shot]')"))

    c.eval("""edit.setEditSession(null);
        q('[data-gen-shot]').click()""")
    wait("!!q('#job-modal:not([hidden]) #jm-prompt')")
    check("分镜生成草稿送达指定集、镜，仅在本次打开提交框",
          c.eval(f"""q('#jm-prompt').value==='镜头1' && +q('#jm-project').value==={pid}
            && /集 ID {first} · 镜 ID {one}(?![0-9])/.test(q('#jm-link').textContent)
            && !location.hash.includes('a{one}') && !nav.takeJobPrefill()"""))
    c.eval("go({module:'generate',sub:0})")
    wait("!!q('#job-modal[hidden]')")
    check("普通入口重开生成中心不会复用预填", c.eval("!q('#jm-prompt').value && !nav.takeJobPrefill()"))

    c.cmd('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=1, mobile=False)
    c.eval("""window.knCalls=[];
        for(const key of ['knowledgeAffixes','knowledgeConsistency']){
          const original=api[key]; api[key]=(...args)=>{knCalls.push(key);return original(...args)};
        }
        go({module:'knowledge',sub:1})""")
    wait("!!q('#kn-scan-btn')")
    check("矛盾审阅只读取对应清单，侧栏与页内名称一致",
          c.eval("""knCalls.join()==='knowledgeConsistency' && !q('#kn-affix-form')
            && q('.nav-item.on').closest('.nav-group').querySelector('.sub.on').textContent.trim()==='矛盾审阅'
            && q('.sub-chip.blue').textContent.trim()==='矛盾审阅' && location.hash==='#knowledge/1'"""))
    c.eval("q('.sub-chip[data-sub=\"0\"]').click()")
    wait("!!q('#kn-affix-form')")
    c.eval("""q('#kn-affix-name').value='未保存的词缀';q('#kn-affix-name').dispatchEvent(new Event('input',{bubbles:true}));
        q('.sub-chip[data-sub="1"]').click()""")
    wait("!!q('#kn-scan-btn')")
    c.eval("""q('.sub-chip[data-sub="0"]').click()""")
    wait("!!q('#kn-affix-form')")
    check("切至画风词缀只读词缀，并同步地址与菜单",
          c.eval("""knCalls.join()==='knowledgeConsistency,knowledgeAffixes,knowledgeConsistency,knowledgeAffixes'
            && !q('#kn-scan-btn') && q('#kn-affix-name').value==='未保存的词缀'
            && q('.sub-chip.blue').getBoundingClientRect().width>0 && q('.kn-panel').getBoundingClientRect().right<=390
            && q('.nav-item.on').closest('.nav-group').querySelector('.sub.on').textContent.trim()==='画风词缀'
            && q('.sub-chip.blue').textContent.trim()==='画风词缀' && location.hash==='#knowledge/0'"""))

    c.cmd('Emulation.clearDeviceMetricsOverride')
    check("无权限入口拒绝跳转和预填，不改集",
          c.eval(f"""(()=>{{store.permissions=[];
            return !go({{module:'models',sub:1}}) && !go({{module:'generate',jobPrefill:{{projectId:{pid}}}}})
              && !go({cross}) && !writes.length && !nav.takeJobPrefill();}})()"""))
    c.eval("location.hash='#models/1'")
    wait("location.hash==='#overview'")
    check("无权限直达退回模块地图，不提供无权入口", c.eval("""!q('.mod[data-go="models"]')
          && !q('[data-go="pipeline"]') && !q('[data-go="composition"]') && !!q('.mod[data-go="writing"]')"""))

    show()
    c.eval(f"""const save=api.setContext;
        api.setContext=(p,e)=>new Promise(resolve=>{{window.release=()=>{{api.setContext=save;resolve(save(p,e))}}}});
        go({cross})""")
    wait("!!window.release")
    c.eval(f"""jump({two});window.dispatchEvent(new CustomEvent('app:refresh'));""")
    time.sleep(0.12)
    c.eval("release()")
    wait("q('#sw-summary')?.value==='镜头2'")
    check("慢跨项目写回后又选原项目的镜头，最后选择同时落库和显示",
          at_shot(1) and c.eval("writes") == [[new_pid, eid], [pid, second]] and c.eval("loads") == [two])

    show(episode=first)
    c.eval(f"""window.delay=400;jump({one})""")
    wait("loads.length===1")
    c.eval("go({module:'knowledge',sub:0})")
    wait("!!q('#kn-affix-form')")
    time.sleep(0.45)
    check("慢镜头已开始渲染，转去其他模块不残留镜头详情或返回位置",
          c.eval("""!nav.getParam('shot') && !nav.getShotEntry() && location.hash==='#knowledge/0'
            && !writes.length && !window.__errs.length"""))

    docs = [bc.api(f"/api/projects/{pid}/documents", token, "POST",
                   {"kind": "novel", "title": "文档" + name, "content": "正文" + name})["id"]
            for name in ("甲", "乙")]
    c.eval(f"""location.hash='#writing/0/a{docs[0]}'""")
    wait("q('#doc-text')?.value.trim()==='正文甲'")
    c.eval(f"""q('#doc-text').value='未保存的甲';q('#doc-text').dispatchEvent(new Event('input'));
        q('[data-doc="{docs[1]}"]').click()""")
    wait("!!q('[data-edit-error]')")
    c.eval("q('[data-edit-error]').closest('.modal').querySelector('[data-cancel]').click()")
    time.sleep(0.15)
    check("编辑中取消切稿，保留正文和原稿的深链",
          c.eval(f"""q('#doc-text').value==='未保存的甲' && location.hash==='#writing/0/a{docs[0]}'
              && nav.getParam('writing')==={docs[0]} && !q('[data-edit-error]')"""))
    c.eval(f"""q('[data-doc="{docs[1]}"]').click()""")
    wait("!!q('[data-edit-error]')")
    c.eval("q('[data-edit-error]').closest('.modal').querySelector('[data-discard]').click()")
    wait("q('#doc-text')?.value.trim()==='正文乙'")
    check("确认切稿只询问一次，正文与新稿深链同步",
          c.eval(f"""location.hash==='#writing/0/a{docs[1]}' && nav.getParam('writing')==={docs[1]}
              && !q('[data-edit-error]')"""))


def check_frontend(frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (browser, session):
        run(browser, session)
    failed = [name for name, ok, _ in bc.results if not ok]
    print(f"{len(bc.results) - len(failed)}/{len(bc.results)} 通过")
    return failed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutate", choices=("prefill", "snapshot"))
    mutation = parser.parse_args().mutate
    if mutation == "snapshot":
        with bc.mutated_frontend("js/views/writing-shot-editor.js",
                                 "const readOnly = store.currentEpisodeId !== shotCache.episodeId;",
                                 "const readOnly = false;") as frontend:
            failed = check_frontend(frontend)
            assert failed == ["切集在途只供核对原集搭配，不开放即将卸载的输入和保存"], failed
            print("变异已验红 · 切集在途可编辑旧表")
    elif mutation == "prefill":
        before = "  if (hasView(id) && !canVisit(id)) return false;"
        with bc.mutated_frontend("js/router.js", before,
                                 before + "\n  if (options.jobPrefill) setJobPrefill(options.jobPrefill);") as frontend:
            failed = check_frontend(frontend)
            assert failed == ["取消一次拦住连点的两次跳转，生成和巡检都不残留草稿"], failed
            print("变异已验红 · 草稿提前交接")
    else:
        failed = check_frontend()
        assert not failed, failed
