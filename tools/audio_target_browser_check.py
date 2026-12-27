"""独立空库与 Chrome 验收镜头→音频、配音与巡检目标。批量请求仅记录参数，不调用引擎。"""
from __future__ import annotations

import json

import production_browser_check as bc

mc = bc.mc


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    project = post("/api/projects", name="验收·音频定位", description="", tags=[])
    episodes, shots = [], []
    for i in range(1, 5):
        episode = post(f"/api/projects/{project}/episodes", title=f"集{i}")
        episodes.append(episode)
        if i == 1:  # 特意错开集 ID 与镜 ID，防止把两者混用的实现误过。
            post(f"/api/episodes/{episode}/shots", summary="序镜", prompt="拂晓", duration=5, asset_ids=[])
        shots.append(post(f"/api/episodes/{episode}/shots",
                          summary=f"镜{i} · 码头远景，雨声停下后再看向水面的倒影，镜头缓慢拉近",
                          prompt="拂晓", duration=5, asset_ids=[]))
    bc.api("/api/context", token, "PUT", {"project_id": project, "episode_id": episodes[-1]})
    return {"project": project, "episodes": episodes, "shots": shots}


def check(c, token, data):
    def wait(expr):
        assert bc.wait_for(c, expr) is True, expr

    shot = data["shots"][-1]
    episode = data["episodes"][-1]
    mc.go(c, f"{mc.BASE}/#shot/0/a{shot}")
    button = "[...document.querySelectorAll('[data-goto]')].find(b=>b.textContent.includes('去音频中心'))"
    wait("!!" + button)
    c.eval(f"performance.clearResourceTimings();({button}).click()")
    wait("!!document.querySelector('#audio-ep')")
    first = c.eval(r"""(()=>{
      const q=s=>document.querySelector(s);
      return {episode:+q('#audio-ep').value,shot:+q('#audio-shot').value,header:q('#cur-episode').textContent,
        requests:performance.getEntriesByType('resource').map(x=>x.name.match(/episodes\/(\d+)\/shots$/))
          .filter(Boolean).map(m=>+m[1])};
    })()""")
    print("镜头跳转", first, flush=True)
    checks = {
        "target": first["episode"] == episode and first["shot"] == shot and first["header"] == "第 4 集",
        "oneShotRequest": first["requests"] == [episode],
    }
    checks["deepLink"] = c.eval("location.hash") == f"#audio/0/a{shot}"
    c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
    checks["narrow"] = c.eval("""['.audio-new .row','.audio-batch-bar'].every(selector=>{
      const el=document.querySelector(selector);
      return el && el.scrollWidth-el.clientWidth<=1 && el.getBoundingClientRect().right<=390;
    })""")
    c.cmd("Emulation.clearDeviceMetricsOverride")
    # Page.reload 可在旧文档销毁前返回。只允许新页面的分集、镜头控件满足等待。
    previous = c.eval("performance.timeOrigin")
    c.cmd("Page.reload", ignoreCache=True)
    mc.wait_document(c, f"audio/0/a{shot}", "body:has(#audio-ep):has(#audio-shot)", previous, timeout=5)
    checks["reloadLink"] = c.eval("location.hash") == f"#audio/0/a{shot}"
    checks["reload"] = c.eval("""[+document.querySelector('#audio-ep').value,
                                    +document.querySelector('#audio-shot').value]""") == [episode, shot]
    c.eval("""document.querySelector('#audio-text').value='潮水回来了';
              document.querySelector('#audio-speaker').value='听澜';
              document.querySelector('#audio-add').click()""")
    wait("document.querySelector('.audio-text')?.textContent.includes('潮水回来了')")
    clips = bc.api(f"/api/projects/{data['project']}/audio-clips", token)
    checks["clipWritten"] = len(clips) == 1 and (clips[0]["episode_id"], clips[0]["shot_id"]) == (episode, shot)
    checks["afterSave"] = c.eval("""!document.querySelector('#audio-text').value &&
        document.querySelector('#audio-batch-preview')?.textContent.includes('待配音 1 条') &&
        document.querySelector('#audio-batch-preview')?.textContent.includes('不入队')""")
    checks["initialJs"] = not c.eval("window.__errs")
    # 只记录批量参数。等待巡检弹窗真实挂载，核实已选集与目标，不提交任务。
    actions = c.eval("""(async()=>{
      const {api}=await import('/js/api.js');
      let batch;
      api.batchEpisodeTts=async(pid,eid,body)=>{batch={pid,eid,body};return new Promise(()=>{})};
      const q=s=>document.querySelector(s);
      q('#audio-batch-submit').click();
      const label=q('#audio-batch-tts').textContent,preview=q('#audio-batch-preview')?.textContent;
      q('#audio-batch-tts').click();
      q('#au-agent-audit').click();
      return {batch,label,preview};
    })()""")
    wait("!!document.querySelector('#ag-modal:not([hidden]) #ag-ep')")
    actions["audit"] = c.eval("+document.querySelector('#ag-ep').value")
    actions["goal"] = c.eval("document.querySelector('#ag-goal').value.includes('配音')")
    print("批量与巡检", actions, flush=True)
    checks["sameEpisode"] = actions.get("audit") == episode and actions["goal"] and actions.get("batch") == {
        "pid": data["project"], "eid": episode, "body": {"overwrite_existing": False, "auto_submit": True},
    }
    checks["batchPreview"] = "第 4 集" in actions["label"] and "1 镜" in actions.get("preview", "") and (
        "自动" in actions.get("preview", "")
    )
    mc.go(c, mc.BASE + "/#audio/0")
    wait("!!document.querySelector('#audio-ep')")
    c.eval("window.seed = " + json.dumps(data))
    checks.update(c.eval("""(async()=>{
      const {project,episodes:[a,b,c,d],shots:[x,y,z,w]}=seed;
      const {api}=await import('/js/api.js'),{store}=await import('/js/store.js');
      const {gotoEntry}=await import('/js/goto.js'),{renderView}=await import('/js/router.js');
      const shots=api.shots,save=api.setContext,clips=api.audioClips;
      const q=id=>document.getElementById(id),checks={};
      const wait=async fn=>{
        for(let i=0;i<200;i++){
          if(fn())return;
          await new Promise(resolve=>setTimeout(resolve,15));
        }
        throw Error('等待超时 '+fn);
      };
      const change=(id,value)=>{
        const el=q(id); el.value=value; el.dispatchEvent(new Event('change',{bubbles:true}));
      };
      const choose=id=>change('audio-ep',id);
      const selected=()=>+q('audio-ep').value;
      const hasShot=id=>[...q('audio-shot').options].some(o=>+o.value===id);
      const locked=()=>['audio-add','audio-batch-tts','au-agent-audit'].every(k=>q(k).disabled);
      const ready=()=>['audio-add','audio-batch-tts','au-agent-audit'].every(k=>!q(k).disabled);
      const goto=(episode_id,shot_id,project_id=project)=>gotoEntry({module:'audio',sub:0,
        project_id,episode_id,shot_id});
      checks.noEntry=selected()===d && !q('audio-shot').value && hasShot(w) && ready();
      q('audio-speaker').value='草稿说话人';
      q('audio-text').value='尚未登记';
      q('audio-kind').value='narration';
      const draft=()=>q('audio-speaker').value==='草稿说话人' && q('audio-text').value==='尚未登记'
        && q('audio-kind').value==='narration';
      let release;
      api.shots=id=>id===b ? new Promise(resolve=>{release=()=>resolve(shots(id))}) : shots(id);
      choose(b);
      checks.pendingDisabled=locked() && q('audio-shot').disabled;
      await wait(()=>release);
      choose(c);
      await wait(()=>selected()===c && hasShot(z) && ready());
      await release();
      await new Promise(resolve=>setTimeout(resolve,100));
      checks.latest=selected()===c && hasShot(z) && !hasShot(y) && !q('audio-shot').value &&
        store.currentEpisodeId===c && (await api.context()).episode_id===c &&
        q('cur-episode').textContent==='第 3 集' && q('audio-batch-tts').textContent.includes('第 3 集');
      checks.switchDraft=draft();
      api.shots=shots;
      change('audio-shot',z);
      await renderView('audio');
      checks.manualShot=+q('audio-shot').value===z && location.hash.endsWith('/a'+z) && draft();
      api.setContext=async()=>{throw Error('模拟写回失败')};
      choose(b);choose(a);
      await wait(()=>selected()===c && hasShot(z) && ready());
      checks.rollback=store.currentEpisodeId===c && +q('audio-shot').value===z && draft();
      api.setContext=save;
      api.shots=async id=>{if(id===b)throw Error('模拟读取失败');return shots(id)};
      choose(b);
      await wait(()=>!!document.querySelector('[data-retry]'));
      checks.readFailed=locked() && q('audio-shot').disabled && !hasShot(z) && draft()
         && !!document.querySelector('.audio-text');
      api.shots=shots;
      document.querySelector('[data-retry]').click();
      await wait(()=>selected()===b && hasShot(y) && ready());
      checks.retry=draft() && !q('audio-shot').value;
      checks.wrongProject=!goto(a,x,project+1) && selected()===b;
      goto(b,w);
      await wait(()=>q('audio-shot').value==='missing');
      checks.wrongShot=locked() && hasShot(y);
      change('audio-shot','');
      checks.explicitUnbound=ready() && !location.hash.includes('/a');
      goto(a,x);
      await wait(()=>selected()===a && +q('audio-shot').value===x && ready());
      checks.crossEpisode=(await api.context()).episode_id===a && store.currentEpisodeId===a
        && q('cur-episode').textContent==='第 1 集' && !q('audio-text').value;
      api.audioClips=async()=>{throw Error('模拟台账失败')};
      await renderView('audio');
      checks.unknownCounts=q('audio-batch-tts').disabled && !q('audio-add').disabled
        && q('audio-batch-preview').textContent.includes('重试');
      api.audioClips=clips;
      await store.selectEpisode(d);
      await wait(()=>selected()===d && ready());
      checks.headerSwitch=hasShot(w) && !q('audio-shot').value && !location.hash.includes('/a');
      await store.selectEpisode(null);
      await wait(()=>selected()===0);
      checks.empty=locked() && !hasShot(w);
      choose(c);
      await wait(()=>selected()===c && ready());
      checks.recovered=hasShot(z) && q('cur-episode').textContent==='第 3 集';
      checks.noErrors=window.__errs.length===0;
      return checks;
    })()"""))
    return checks


def main():
    with bc.isolated_browser() as (c, token):
        checks = check(c, token, seed(token))
        print(json.dumps(checks, ensure_ascii=False))
        assert all(checks.values()), [name for name, result in checks.items() if not result]
        print(f"{len(checks)}/{len(checks)} 通过")


if __name__ == "__main__":
    main()
