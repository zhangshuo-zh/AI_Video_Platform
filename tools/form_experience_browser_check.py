"""临时库真实保存用户和分镜，校验失败不写库。模型和价格使用桩，无 Worker。"""

import argparse
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "refresh": (
        "js/views/models/monitor.js",
        "restoreFieldError(ops);",
        "",
        "并发上限",
    ),
    "expand": (
        "js/ui/form-feedback.js",
        "if (p.matches('details')) p.open = true;",
        "",
        "折叠展开",
    ),
    "rate": (
        "js/views/asset-studio.js",
        "!(ttsRate >= 0.5 && ttsRate <= 2)",
        "false",
        "语速范围",
    ),
    "count": (
        "js/views/models/monitor.js",
        "count < 1 || count > 8",
        "count < 1",
        "启动数量",
    ),
    "limit": (
        "js/views/models/monitor.js",
        "if (invalid) {\n      invalidateRisk(root);",
        "if (false) {\n      invalidateRisk(root);",
        "并发上限",
    ),
    "daemon": (
        "js/views/models/monitor.js",
        "if (!Number.isInteger(desired) || !input.validity.valid)",
        "if (false)",
        "守护范围",
    ),
    "roles": (
        "js/views/system-users.js",
        "el.dataset.newRole",
        "el.dataset['new-role']",
        "用户角色回读",
    ),
    "edit": (
        "js/views/system-users.js",
        "el.dataset.editRole",
        "el.dataset['edit-role']",
        "用户角色回读",
    ),
    "duration": (
        "js/views/storyboard-editor.js",
        'step="any" inputmode="decimal"',
        'step="1" inputmode="decimal"',
        "短镜头",
    ),
    "trim": (
        "js/views/shot-workbench.js",
        "trim_in_ms: Number(inNum.value)",
        "trim_in_ms: Math.max(0, Number(inNum.value))",
        "粗剪不静默修正",
    ),
    "hint": (
        "js/model-submission.js",
        "if (Number.isFinite(p.default))",
        "if (p.default && Number.isFinite(p.default))",
        "参数说明",
    ),
    "focus": (
        "js/ui/form-feedback.js",
        "target.focus({ preventScroll: true });",
        "",
        "字段定位",
    ),
}

PROBE = (
    bc.FORM_RECORDER
    + r"""
window.setup = async () => {
  const {renderView} = await import('/js/router.js');
  window.go = (id,sub=0,param='') => renderView(id,{sub,param});
  window.pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
  window.setField = (sel,value) => {
    const el=q(sel);
    el.value=value;
    for (const event of ['input','change']) el.dispatchEvent(new Event(event,{bubbles:true}));
  };
  window.issue = sel => {
    const el=q(sel), rect=el.getBoundingClientRect();
    const described = (el.getAttribute('aria-describedby')||'').split(/\s+/).map(id=>document.getElementById(id));
    return el.getAttribute('aria-invalid')==='true' && el===document.activeElement &&
      described.some(e=>e?.textContent && visible(e)) &&
      document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2)===el;
  };
  window.writes=[];
  window.preventShot=false;
  const original=window.fetch;
  const routes=['local','cloud'].map(backend=>({
    provider:'mock',capability:'video',backend,health_state:'ok',backend_label:backend,
    model:'demo',models:[{code:'demo',params:[
      {name:'width',type:'int',min:64,max:1920,multiple_of:16,default:512},
      {name:'seed',type:'int',min:0,default:0},
      {name:'preview',type:'bool',default:false},
      {name:'strength',type:'float',min:0,max:1,default:0.5}
    ]}]
  }));
  routes.push({...routes[0],capability:'text',adapter_label:'文字演练'});
  window.fetch=async (input,opts={})=>{
    const path=new URL(input.url||input,location.href).pathname;
    const method=opts.method||input.method||'GET';
    const reply=(obj,status=200)=>new Response(JSON.stringify(obj),
      {status,headers:{'Content-Type':'application/json'}});
    if (path==='/api/providers/available') return reply(routes);
    if (path==='/api/providers/current') return reply(routes.slice(0,1));
    if (method==='GET') return original(input,opts);
    writes.push(path);
    if (/jobs|pipeline|seasons|worker|asset-generations/.test(path) || (window.preventAsset && path.endsWith('/assets')) || (preventShot && /shots/.test(path)))
      return reply({detail:'隔离拦截'},422);
    return original(input,opts);
  };
};
"""
)


def check(c, token, screens):
    pid = bc.api("/api/projects", token, "POST", {"name": "初夏短片"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "潮汐"})[
        "id"
    ]
    url = f"/api/episodes/{eid}/shots"
    first = bc.api(url, token, "POST", {"summary": "海边", "duration": 2})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    failures = set()
    js = c.eval

    def wait(condition):
        assert bc.wait_for(c, f"Boolean({condition})"), (
            condition,
            js(
                "[location.hash,window.__errs,document.body.innerText.slice(0,220),document.activeElement?.id,window.writes]"
            ),
        )

    def expect(value, name):
        if not value:
            failures.add(name)
            print("未通过", name, flush=True)

    def snap(label):
        bc.capture(c, screens, f"{theme}-{label}")

    for theme, width, height in [("day", 1280, 800), ("night", 390, 844)]:
        bc.viewport(c, width, height)
        init = c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source=f"localStorage.setItem('fv.theme','{theme}')",
        )
        c.cmd("Page.navigate", url=f"{bc.BASE}/?forms={theme}#projects")
        wait(f"location.search==='?forms={theme}' && window.q && q('#proj-sort')")
        c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=init["identifier"])
        js("setup()")

        js("q('#btn-new-project').click()")
        wait("visible(q('#np-name'))")
        js("q('#np-create').click();pause(250)")
        expect(js("issue('#np-name')"), "字段定位")
        snap("project")
        js("setField('#np-name','潮汐');pause(50)")
        expect(
            js("""q('#np-name').getAttribute('aria-invalid')!=='true' && q('#np-err').hidden &&
                  q('#np-name').getAttribute('aria-describedby').includes('np-name-hint')"""),
            "保留说明",
        )
        js("q('#np-cancel').click();go('writing',2)")
        wait("visible(q('#shot-new'))")
        js("q('#shot-new').click()")
        wait("visible(q('#sm-save')) && !q('#sm-save').disabled")
        js("pause(230)")
        expect(
            js(
                "q('#sm-duration').value==='5' && q('#sm-summary').ariaRequired==='true'"
            ),
            "镜头必填与默认值",
        )
        js(
            "setField('#sm-summary','潮水漫过台阶');setField('#sm-duration',61);q('#sm-save').click();pause(120)"
        )
        expect(
            js("issue('#sm-duration') && q('#sm-summary').value==='潮水漫过台阶'"),
            "字段定位",
        )
        snap("duration")
        js("setField('#sm-duration','0.5')")
        expect(
            js(
                "q('#sm-duration').validity.valid && !q('#sm-duration').hasAttribute('aria-invalid')"
            ),
            "短镜头",
        )
        js("q('#sm-save').click()")
        wait("!q('#shot-modal:not([hidden])') && !q('#sm-save:disabled')")
        assert bc.api(url, token)[-1]["duration"] == 0.5
        js(f"go('shot',0,'{first}')")
        wait("visible(q('#sw-trim-save'))")
        js(
            "preventShot=true;writes=[];setField('#sw-trim-in-num','-1');q('#sw-trim-save').click();pause(200)"
        )
        expect(
            js(
                "!writes.length && q('#sw-trim-in-num').value==='-1' && q('#sw-trim-in-num').ariaInvalid==='true'"
            ),
            "粗剪不静默修正",
        )
        snap("trim")
        js(
            "writes=[];setField('#sw-trim-in-num',250);setField('#sw-trim-out-num',200);q('#sw-trim-save').click();pause(140)"
        )
        expect(js("issue('#sw-trim-out-num') && !writes.length"), "字段定位")
        js("setField('#sw-trim-in-num',100);q('#sw-edit').click();pause(200)")
        expect(js("!q('#sw-trim-out-num').hasAttribute('aria-invalid')"), "联动清除")
        js("setField('#sw-trim-out','2.5');q('#sw-save').click();pause(120)")
        expect(js("issue('#sw-trim-out') && !writes.length"), "字段定位")
        js("""q('[data-close=sw-modal]').click();preventShot=false;go('generate')""")
        wait("visible(q('#gen-new'))")
        js("q('#gen-new').click()")
        wait("visible(q('#jm-submit')) && visible(q('[data-param=width]'))")
        js("pause(230);setField('#jm-prompt','');q('#jm-submit').click();pause(130)")
        expect(js("issue('#jm-prompt')"), "字段定位")
        expect(
            js("""q('[data-param=width]').value==='512' && q('[data-param=seed]').value==='0'
          && !q('[data-param=preview]').checked && q('[data-param=seed]').closest('label').innerText.trim().endsWith('默认 0')
          && ['16 的倍数','默认关闭','64 至 1920']
          .every(t=>q('#jm-params').innerText.includes(t))"""),
            "参数说明",
        )
        js("""setField('#jm-prompt','海边的潮汐');setField('[data-param=width]',513);
            q('#jm-submit').click();pause(160)""")
        expect(
            js("""issue('[data-param=width]') && q('#jm-error').innerText.includes('16') &&
            q('#jm-prompt').value==='海边的潮汐'"""),
            "字段定位",
        )
        snap("job")
        js("setField('[data-param=width]',512);setField('#jm-mode','cloud')")
        wait("visible(q('#jm-confirm'))")
        for key, bad, good in [
            ("qty", "0.0001", "0.01"),
            ("price", "0.1234567", "0.125"),
            ("source", " ", "试算"),
        ]:
            js(f"setField('#jm-{key}','{bad}');q('#jm-submit').click();pause(120)")
            expect(js(f"issue('#jm-{key}') && !q('#jm-confirm').checked"), "字段定位")
            if key == "price":
                snap("cost")
            js(f"setField('#jm-{key}','{good}')")
        js("q('#jm-submit').click();pause(140)")
        expect(js("issue('#jm-confirm') && !q('#jm-confirm').checked"), "字段定位")
        assert not js("writes.some(p=>p.includes('jobs'))")
        js("q('#jm-cancel').click();go('pipeline',2)")
        wait("visible(q('[data-new-season]'))")
        js("q('[data-new-season]').click();pause(250)")
        js("""qa('#season-eps input').forEach(e=>e.checked=false);
          q('[data-season-ok]').click();pause(140)""")
        expect(js("issue('#season-eps input')"), "字段定位")
        snap("season")
        js("q('[data-season-all]').click()")
        expect(
            js("q('#season-modal-err').hidden && q('#season-eps input').checked"),
            "整季纠错",
        )
        js("q('[data-season-cancel-modal]').click();go('assets',1)")
        wait("visible(q('#as-tts-rate')) && q('[data-slot=text] option:nth-child(2)')")
        js("setField('[data-slot=text]','mock|demo')")
        wait("q('#as-p-text-width') && visible(q('#as-gen-text'))")
        js("""writes=[];window.preventAsset=true;setField('#as-draft-name','桥头的旅人');
           const param=q('#as-p-text-width');param.closest('details').open=true;
           setField('#as-p-text-width',513);param.closest('details').open=false;
           q('#as-gen-text').click();pause(170)""")
        expect(
            js("q('#as-p-text-width').closest('details').open && !writes.length"),
            "折叠展开",
        )
        if js("q('#as-p-text-width').closest('details').open"):
            expect(js("issue('#as-p-text-width')"), "字段定位")
        snap("advanced")
        js("""setField('#as-p-text-width',512);setField('#as-tts-rate','2.25');
            q('[data-save-text]').click();pause(200)""")
        expect(
            js("""!writes.length && q('#as-tts-rate').ariaInvalid==='true'
            && q('#as-tts-rate').value==='2.25' && q('#as-draft-name').value==='桥头的旅人'"""),
            "语速范围",
        )
        snap("rate")
        js("window.preventAsset=false;go('models',3)")
        wait("visible(q('#mc-conc-global')) && visible(q('#mc-daemon-desired'))")
        js("""(async()=>{
            const {api}=await import('/js/api.js');
            window.limits=[];window.daemons=[];window.starts=[];
            api.startWorkers=async body=>{starts.push(body);throw Error('模拟未启动')};
            api.setWorkerConcurrency=async body=>{ limits.push(body);throw Error('模拟未保存') };
            api.setWorkerDaemon=async body=>{ daemons.push(body);throw Error('模拟未保存') };
        })()""")
        js("""setField('#mc-wp-count',9);q('#mc-wp-start').click();
            window.oldCount=q('#mc-wp-count');q('#mc-log-follow').click();pause(160)""")
        assert js("!oldCount.isConnected")
        expect(
            js("!starts.length && q('#mc-wp-count').ariaInvalid==='true'"), "启动数量"
        )
        js("setField('#mc-wp-count',1)")
        for number in ("-2", "1.5", "65"):
            js(
                f"setField('#mc-conc-global','{number}');q('#mc-conc-save').click();pause(150)"
            )
            expect(
                js(f"""!limits.length && q('#mc-conc-global').value==='{number}'
                && q('#mc-conc-global').ariaInvalid==='true'"""),
                "并发上限",
            )
        js(
            """window.oldLimit=q('#mc-conc-global');q('#mc-log-follow').click();pause(130)"""
        )
        assert js("!oldLimit.isConnected")
        expect(
            js("""q('#mc-conc-global').ariaInvalid==='true' && q('#mc-conc-global').value==='65' &&
            q('#mc-conc-msg').innerText.includes('64')"""),
            "并发上限",
        )
        snap("limit")
        js("""limits=[];setField('#mc-conc-global','');setField('#mc-conc-per-video',0);
            q('#mc-conc-save').click();pause(160)""")
        assert js(
            "limits.length===1 && limits[0].global_max===null && limits[0].per.video===0 && !limits[0].acknowledge_risk"
        )
        js("""setField('#mc-daemon-desired',9);
            q('#mc-daemon-desired').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
            pause(700)""")
        expect(
            js("""!daemons.length && q('#mc-daemon-desired').ariaInvalid==='true' &&
            q('#mc-daemon-desired').value==='9'"""),
            "守护范围",
        )
        js("daemons=[];setField('#mc-daemon-desired',2);pause(730)")
        assert js("daemons.length===1 && daemons[0].desired===2")
        js("go('system-config')")
        wait("visible(q('#nu-create'))")
        js("setField('#nu-username','非英文');q('#nu-create').click();pause(170)")
        expect(
            js("issue('#nu-username') && !writes.includes('/api/users')"), "字段定位"
        )
        snap("user")
        user = f"test-{theme}"
        js(
            f"setField('#nu-username','{user}');setField('#nu-pass',crypto.randomUUID());q('#nu-create').click()"
        )
        wait("writes.includes('/api/users') && visible(q('#nu-create'))")

        def read_user(user=user):
            return next(
                (u for u in bc.api("/api/users", token) if u["username"] == user), None
            )

        record = read_user()
        expect(record and record["roles"] == ["viewer"], "用户角色回读")
        if record:
            uid = record["id"]
            wait(f"q('[data-edit-roles=\"{uid}\"]')")
            js(f"q('[data-edit-roles=\"{uid}\"]').click()")
            other = js("""q('[data-edit-role=viewer]').click();
                const other=q('[data-edit-role]:not([data-edit-role=viewer]):not([data-edit-role=admin])');
                other.click();q('#rm-save').click();other.dataset.editRole""")
            wait(
                "writes.some(p=>p.endsWith('/roles')) && (!q('#rm-save') || !q('#rm-save').disabled)"
            )
            expect(read_user()["roles"] == [other], "用户角色回读")
        assert not js(
            "writes.some(p=>/jobs|pipeline|seasons|worker|asset-generations/.test(p))"
        ), js("writes")
        assert not js("window.__errs.length"), js("window.__errs")
        print(theme, sorted(failures), flush=True)
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutation", choices=MUTATIONS)
    group.add_argument("--frontend", type=Path)
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    ctx = bc.mutated_frontend(*change[:3]) if change else nullcontext(args.frontend)
    with (
        ctx as frontend,
        bc.isolated_browser(PROBE, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        result = check(c, token, args.screens)
    expected = {change[3]} if change else set()
    if args.mutation == "refresh":
        expected.add("启动数量")
    assert result == expected, result
    print("已拦截 " + "、".join(sorted(result)) if change else "双主题表单与参数通过")
