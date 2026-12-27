"""系统设置隔离演练。临时库和临时快照，不启动推理或还原现役数据。"""

import argparse
import json
import os
import secrets
import shutil
from contextlib import closing
from pathlib import Path
import tempfile
import production_browser_check as bc

SIZES = [
    (1440, 900),
    (1280, 800),
    (2560, 1440),
    (1024, 768),
    (820, 1180),
    (390, 844),
    (320, 568),
    (844, 390),
]
SCRIPT = """
window.q=s=>document.querySelector(s);
window.qa=s=>[...document.querySelectorAll(s)];
window.hit=s=>{const e=q(s);if(!e?.getClientRects().length||e.disabled)throw Error('不可用 '+s);e.click()};
window.set=(s,v)=>{const e=q(s);e.value=v;for(const type of ['input','change'])e.dispatchEvent(new Event(type,{bubbles:true}))};
window.fits=()=>document.documentElement.scrollWidth<=innerWidth+1;
window.sent=[];window.writes=[];window.bad=[];window.reads=[];window.fail='';
const fetchOriginal=window.fetch;
window.fetch=function(u,opt={}){
 const url=new URL(u.url||u,location), p=url.pathname, method=opt.method||'GET';
 if(url.origin!==location.origin){bad.push(p);throw Error('非本机请求')}
 if(p.startsWith('/api/')&&method!=='GET'){
  if(!/^[/]api[/](system[/]backups[/](database|[A-Za-z0-9_.-]+[/]verify)|roles[/][0-9]+[/]permissions|users[/][0-9]+[/]roles)$/.test(p)||method==='DELETE'){
    bad.push(p);throw Error('意外请求 '+p)
  }
  writes.push([method,p]);
  if(p.startsWith('/api/roles/')||p.startsWith('/api/users/'))sent.push(JSON.parse(opt.body));
 } else reads.push(p);
 if(fail===p)return Promise.resolve(Response.json({detail:'模拟服务中断'},{status:503}));
 return fetchOriginal.apply(this,arguments);
};
"""


def seed(token, after=True):
    import config
    from db import get_conn
    from repositories.users import users
    from repositories.config_log import record

    assert config.DB_PATH.resolve().is_relative_to(bc.mc.TMP.resolve())
    owner = bc.mc._admin_id()
    names = [
        "林音",
        "陈知夏",
        "许海",
        "顾景言",
        "苏青",
        "周远舟",
        "顾北",
        "梁静",
        "林小雨",
        "温叙",
        "谢晚",
        "俞文",
        "沈遥",
        "沉浸式环境声音制作团队 · 长名称校对",
    ]
    for n, name in enumerate(names):
        row = users.create(
            "studio.%02d" % n,
            name,
            "no-login",
            must_change_password=n in (1, 7),
            role_codes=[["editor"], ["viewer"], ["viewer", "editor"], []][n % 4],
        )
        with get_conn() as c:
            c.execute(
                "update app_user set is_active=?,last_login_at=? where id=?",
                (
                    n not in (4, 8),
                    None if n in (1, 7) else f"2026-12-{n + 1:02d} 08:15:00",
                    row["id"],
                ),
            )
    record(
        "model_policy",
        "text",
        "update",
        "调整场景优先级",
        {"private": "TEST-PAYLOAD-MUST-NOT-APPEAR"},
        owner,
    )
    if after:
        import backup
        from repositories.settings_history import note

        for n in range(27):
            note(owner, "role_permissions", "2")
        note(owner, "path_set", "FFMPEG_BIN")
        note(owner, "user_disable", "6")
        full = backup.create(config.DB_PATH.parent / "backups" / "v2-sample")
        legacy = shutil.copytree(full, full.parent / "old-sample")
        (legacy / "payload.jsonl").unlink()
        manifest = legacy / "manifest.json"
        fields = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({key: fields[key] for key in (
            "created_at", "db_bytes", "db_sha256", "schema_version", "file_counts", "source"
        )}))
        assert full.parent == config.DB_PATH.parent / "backups"
        broken = full.parent / "broken-sample"
        broken.mkdir()
        (broken / "platform.db").write_bytes(b"invalid")
        (broken / "SHA256SUMS").write_text("0" * 64 + "  platform.db")
    return owner


def wait(c, expr):
    assert bc.wait_for(c, "Boolean(" + expr + ")", timeout=12) is True, (
        expr,
        c.eval("[location.hash,document.body.innerText.slice(-260),__errs,bad]"),
    )


def visit(c, key, sub, selector):
    c.cmd("Page.navigate", url=bc.BASE + f"/?settingscheck={key}#system-config/{sub}")
    wait(c, f"location.search==='?settingscheck={key}'&&window.q&&q('{selector}')")


def series(c, out, old):
    js = c.eval
    scenes = [
        ("账号", 0, ".ops-accounts"),
        ("角色", 1, ".perm-matrix"),
        ("参数", 2, "#mc-runtime-paths"),
        ("矩阵", 1, ".perm-matrix"),
    ]
    if not old:
        scenes += [("备份", 3, "[data-ss-verify]"), ("日志", 4, "[data-ss-event]")]
    for k, (topic, sub, sel) in enumerate(scenes):
        visit(c, "screen" + str(k), sub, sel)
        for w, h in SIZES:
            bc.viewport(c, w, h)
            theme = "night" if w in (390, 844, 1280) else "day"
            if js("document.documentElement.dataset.theme") != theme:
                js("q('.topbar [data-theme-toggle]').click()")
            wait(c, f"document.documentElement.dataset.theme==='{theme}'")
            js("window.scrollTo({top:0,behavior:'instant'})")
            if topic == "矩阵":
                js(
                    "q('#perm-matrix-card').scrollIntoView({block:'start',behavior:'instant'});window.scrollBy(0,-64)"
                )
            bc.capture(c, out, f"{topic}-{w}", delay=225)
            metrics = js("""(()=>{const bottom=s=>q(s)?Math.round(q(s).getBoundingClientRect().bottom+scrollY):null;
            return [document.documentElement.scrollWidth-innerWidth,bottom('#nu-username'),bottom('.perm-matrix input'),bottom('#mc-secret-values h2'),qa('.table-wrap').filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>el.firstElementChild.className)]})()""")
            print(topic, w, metrics, flush=True)
            assert old or (metrics[0] <= 1 and not metrics[-1]), (topic, w, metrics)
            assert not js("__errs.length||bad.length||writes.length"), js("[__errs,bad,writes]")


def check(c, label, expr):
    assert c.eval("Boolean(" + expr + ")"), (
        label,
        c.eval("[location.hash,document.body.innerText.slice(-310),__errs,bad,writes]"),
    )
    print("通过", label, flush=True)


def verify(c, key):
    js = c.eval
    visit(c, key + "U", 0, "[data-ss-user]")
    js("hit('[data-ss-filter=disabled]')")
    check(
        c,
        "停用筛选",
        """qa('[data-ss-user]:not([hidden])').length===2&&qa('[data-ss-user]:not([hidden])').every(e=>e.innerText.includes('已停用'))""",
    )
    js("hit('[data-ss-clear]');hit('[data-del-user]')")
    check(
        c,
        "删除无危险默认值",
        """q('#du-ok').disabled&&!q('[name=du-mode]:checked')&&!q('#du-target').value""",
    )
    js("hit('#du-cancel')")
    visit(c, key + "R", 1, ".perm-matrix")
    js("hit('.perm-matrix input:enabled');hit('[data-ss-diff]')")
    check(
        c,
        "仅列真实差异",
        """qa('[data-ss-permission]:not([hidden])').length===1&&q('[data-ss-delta]:not([hidden]) span')?.textContent.length>1""",
    )
    js("set('[data-ss-perms]','不存在的权限')")
    check(c, "本列提示筛选外权限", """q('[data-ss-reveal]').getClientRects().length
       && q('th:has(.primary) small').textContent.includes('筛选外 1 项')""")
    js("hit('[data-ss-reveal]')")
    check(c,"找回所有权限差异","""!q('[data-ss-perms]').value && q('[data-ss-reveal]').hidden
        && qa('[data-ss-permission]:not([hidden])').length===1 && !writes.length""")
    js("hit('[data-ss-delta]:not([hidden]) [data-ss-undo]')")
    check(
        c,
        "撤销与基线一致",
        """qa('input[data-perm]').every(el=>el.checked===el.defaultChecked)&&!q('[data-ss-delta]:not([hidden])')""",
    )
    visit(c, key + "B", 3, "[data-ss-verify]")
    check(
        c,
        "恢复需要校验",
        """!q('[data-ss-plan]')&&!q('.ss-guide').innerText.includes('--yes')&&qa('[data-ss-verify]').length>=2""",
    )
    js("""hit('[data-ss-verify="local.broken-sample"]')""")
    wait(c, "q('.ss-backups[aria-busy=false]')")
    check(
        c,
        "损坏备份不可恢复",
        """q('[data-ss-result] .t-bad')?.textContent.includes('校验未通过')&&!q('[data-ss-plan]')""",
    )
    for sample, expected in (("old", "未验证素材内容"), ("v2", "已逐文件核对路径与 SHA-256")):
        js(f"""hit('[data-ss-verify="local.{sample}-sample"]')""")
        wait(c, "q('.ss-backups[aria-busy=false]')&&q('[data-ss-plan]')")
        check(c, "区分文件计数与内容校验", f"q('[data-ss-result]').textContent.includes('{expected}')")
    visit(c, key + "L", 4, "[data-ss-event]")
    check(
        c,
        "游标分页",
        """qa('[data-ss-event]').length===20&&!q('[data-ss-next]').disabled&&q('[data-ss-prev]').disabled""",
    )
    js("""window.firstPage=qa('[data-ss-event]').map(el=>el.dataset.ssEvent);
        set('[data-ss-kind]','role');set('[data-ss-query]','角色');
        fail='/api/system/operations';hit('[data-ss-next]')""")
    wait(c, "q('[data-ss-message]').innerText.includes('读取失败')")
    js("fail='';hit('[data-ss-refresh]')")
    wait(c, "q('[data-ss-event]')")
    check(c, "重试原页并保留本页筛选", """q('[data-ss-range]').innerText.includes('第 2 页')
        && q('[data-ss-kind]').value==='role' && q('[data-ss-query]').value==='角色'
        && qa('[data-ss-event]').every(el=>!firstPage.includes(el.dataset.ssEvent))""")
    js("set('[data-ss-kind]','');set('[data-ss-query]','');hit('[data-ss-refresh]')")
    wait(c, "q('[data-ss-event]')")
    check(c, "常规刷新回到最新页", "q('[data-ss-prev]').disabled && firstPage.includes(q('[data-ss-event]').dataset.ssEvent)")
    js("set('[data-ss-kind]','role');set('[data-ss-query]','角色');fail='/api/system/operations';hit('[data-ss-source=config]')")
    wait(c, "q('[data-ss-message]').innerText.includes('读取失败')")
    check(c, "配置来源隔离", "q('[data-ss-source=config]').getAttribute('aria-pressed')==='true'")
    check(c, "切源失败不保留旧类型", """q('[data-ss-kind]').disabled && !q('[data-ss-kind] option[value=role]')
        && !q('[data-ss-query]').value && !q('[data-ss-event]')""")
    js("fail=''")
    js("hit('[data-ss-source=config]')")
    wait(c, "q('[data-ss-event]')")
    check(
        c,
        "配置来源隔离",
        """qa('[data-ss-event]').length===1&&q('[data-ss-event]').innerText.includes('调用策略')&&!document.body.innerText.includes('TEST-PAYLOAD')""",
    )
    check(c, "无意外写入或脚本错误", "!__errs.length&&!bad.length&&!writes.length")
    check(c, "切源成功恢复类型", """!q('[data-ss-kind]').disabled && q('[data-ss-kind]').selectedIndex===0
        && q('[data-ss-kind] option[value=worker]')""")


def create_once(c, key):
    js = c.eval
    visit(c, key, 3, "[data-ss-verify]")
    js("hit('[data-ss-create]')")
    wait(c, "q('.ui-confirm:not([hidden])')")
    js("hit('[data-d-cancel]')")
    check(c, "取消快照无提交", "!writes.length")
    js("hit('[data-ss-create]')")
    wait(c, "q('.ui-confirm:not([hidden])')")
    js("hit('[data-d-ok]');q('[data-ss-create]').click()")
    wait(c, "q('[data-ss-message]').innerText.includes('已创建')&&q('.ss-selected')")
    check(
        c,
        "快照只创建一次",
        "writes.length===1&&writes[0][1].endsWith('database')&&!q('.ui-confirm:not([hidden])')",
    )


def mutations(c, front):
    for n, (filename, needle, replacement, label) in enumerate(
        [
            ("users", "u => !u.is_active", "u => u.is_active", "停用筛选"),
            ("roles", "excluded += hidden;", "excluded += 0;", "本列提示筛选外权限"),
            (
                "users",
                "duConfirm.value = '';\n        validate();",
                "duConfirm.value = '';\n        duOk.disabled = false;",
                "删除无危险默认值",
            ),
            (
                "roles",
                "const onlyChanges = diff?",
                "const onlyChanges = false && diff?",
                "仅列真实差异",
            ),
            (
                "maintenance",
                "prev.disabled = stack.length <= 1",
                "prev.disabled = false",
                "游标分页",
            ),
            (
                "maintenance",
                "el.onclick = () => load(el.dataset.ssSource);",
                "el.onclick = () => load('settings');",
                "配置来源隔离",
            ),
            ("maintenance", "report.format_version === 2", "true", "区分文件计数与内容校验"),
            ("maintenance", "confirming = true;", "confirming = false;", "快照只创建一次"),
            ("maintenance", "page ? [null] : stack", "[null]", "重试原页并保留本页筛选"),
            ("maintenance", "kind.replaceChildren(new Option('全部类型', ''));", "kind.value = '';", "切源失败不保留旧类型"),
        ]
    ):
        path = front / ("js/views/system-" + filename + ".js")
        original = path.read_text()
        assert original.count(needle) == 1, needle
        path.write_text(original.replace(needle, replacement))
        try:
            if label == "快照只创建一次":
                create_once(c, "duplicate")
            else:
                verify(c, "mutant" + str(n))
        except AssertionError as exc:
            if exc.args[0][0] != label:
                raise
            print("变异精确拦截", label, flush=True)
        else:
            raise AssertionError("未检出 " + label)
        finally:
            path.write_text(original)


def exercise(c, out, token):
    js = c.eval

    def expect(name, expr):
        check(c, name, expr)

    def snap(name):
        if out:
            bc.capture(c, out, name, delay=240)

    def clean():
        expect("无脚本错误与越界请求", "!__errs.length&&!bad.length&&fits()")

    verify(c, "normal")
    visit(c, "account", 0, "[data-ss-user]")
    expect(
        "分页与受保护行",
        """qa('[data-ss-user]:not([hidden])').length===8&&!q('[data-ss-user]').querySelector('button')&&q('[data-ss-user]').textContent.includes('受保护')""",
    )
    js("hit('[data-ss-next]')")
    expect("下一页", """qa('[data-ss-user]:not([hidden])').length===7""")
    js("set('[data-ss-name]','林音');set('[data-ss-role]','editor')")
    expect(
        "账号姓名与角色组合筛选",
        """qa('[data-ss-user]:not([hidden])').length===1&&q('[data-ss-user]:not([hidden])').innerText.includes('studio.00')""",
    )
    js("hit('[data-ss-user]:not([hidden]) [data-edit-roles]');hit('[data-edit-role=viewer]')")
    expect("两角色权限并集", """q('#rm-impact').textContent.includes('已选 2 个角色')""")
    snap("账号授权")
    js(
        "hit('#rm-cancel');hit('[data-ss-user]:not([hidden]) [data-del-user]');hit('[name=du-mode][value=delete]');set('#du-confirm','studio.01')"
    )
    expect("用户名错配阻止连删", "q('#du-ok').disabled")
    js("set('#du-confirm','studio.00')")
    expect(
        "明确选择和输入后方可确认",
        "!q('#du-ok').disabled&&q('#du-ok').textContent.includes('项目')",
    )
    js("hit('[name=du-mode][value=transfer]')")
    expect("移交必须指定接手人", "q('#du-ok').disabled&&!q('#du-target').disabled")
    js("hit('#du-cancel');hit('[data-ss-user]:not([hidden]) [data-del-user]')")
    expect(
        "重开清除处置和确认",
        "!q('#du-confirm').value&&!q('[name=du-mode]:checked')&&q('#du-ok').disabled",
    )
    snap("删除保护")
    js("hit('#du-cancel');hit('[data-ss-clear]');hit('[data-ss-filter=reset]')")
    expect("待改密筛选", "qa('[data-ss-user]:not([hidden])').length===2")
    js("hit('[data-ss-filter=empty]')")
    expect("无角色账号", "qa('[data-ss-user]:not([hidden])').length===3")
    js("hit('[data-ss-clear]');hit('[data-toggle]')")
    wait(c, "q('.ui-confirm:not([hidden])')")
    expect("停用对象明确", "q('[data-d-body]').textContent.includes('studio.00')")
    js(
        "hit('[data-d-cancel]');hit('[data-jump-user]')"
        if js("q('[data-jump-user]').offsetWidth")
        else "hit('[data-d-cancel]')"
    )
    expect("预览取消均未提交", "!writes.length")
    clean()
    js("hit('.ss-page [data-sub=\"1\"]')")
    wait(c, "q('.perm-matrix')")
    expect(
        "最近登录过滤与顺序",
        """qa('.ops-recent tbody tr').length===12&&q('.ops-recent tbody tr').innerText.includes('studio.13')""",
    )
    js(
        """window.save=q('[data-save-role]');window.col=save.dataset.saveRole;window.roleCells=qa('input[data-perm]').filter(el=>el.dataset.role===col);window.expected=roleCells.filter(el=>el.checked).map(el=>el.dataset.perm);roleCells[0].click();roleCells[1].click();hit('[data-ss-diff]');q('#perm-matrix-card').scrollIntoView({block:'center'})"""
    )
    expect(
        "差异筛选不改变权限", "qa('[data-ss-permission]:not([hidden])').length===2&&!writes.length"
    )
    snap("权限差异")
    js("set('[data-ss-perms]','没有匹配的权限')")
    expect("保存前标明两项隐藏变更", """save.closest('th').querySelector('small').textContent.includes('筛选外 2 项')
        && q('[data-ss-reveal]').getClientRects().length && !writes.length""")
    snap("筛选外权限")
    js("hit('[data-ss-reveal]')")
    expect("恢复改动没有写请求", """qa('[data-ss-permission]:not([hidden])').length===2
        && q('[data-ss-diff]').ariaPressed==='true' && !writes.length""")
    js("hit('[data-settings-to=engines]')")
    wait(c, "q('.ui-confirm:not([hidden])')")
    js("hit('[data-d-cancel]')")
    expect("取消保留勾选", "q('.perm-matrix')&&roleCells[0].defaultChecked!==roleCells[0].checked")
    js("save.click();save.click()")
    wait(c, "save.textContent==='已保存'")
    expect(
        "角色并发基线与单次写入",
        "writes.length===1&&JSON.stringify(sent[0].expected_permissions)===JSON.stringify(expected)",
    )
    js("""hit('[data-ss-diff]');set('[data-ss-perms]','project:read')""")
    expect("权限搜索", "qa('[data-ss-permission]:not([hidden])').length===1")
    clean()
    # 另一窗口实际写入同一列。首次保存收到 409，复核两个方向的改动后才二次提交。
    role_id = js("Number(col)")
    url = f"/api/roles/{role_id}/permissions"
    before = next(r["permissions"] for r in bc.api("/api/roles", token) if r["id"] == role_id)
    remote_code = next(code for code in before if code != "project:read")
    incoming = [code for code in before if code != remote_code]
    js("roleCells.find(i=>i.dataset.perm==='project:read').click()")
    bc.api(url, token, "PUT", dict(permissions=incoming, expected_permissions=before))
    js("save.click()")
    wait(c, "q('[data-ss-conflict]:not([hidden])')&&!save.disabled")
    expect(
        "权限冲突保留本地和他人改动",
        f"""writes.length===2&&roleCells.find(i=>i.dataset.perm==='project:read').checked&&
       !roleCells.find(i=>i.dataset.perm==='{remote_code}').checked&&save.textContent==='保存'""",
    )
    assert set(
        next(r["permissions"] for r in bc.api("/api/roles", token) if r["id"] == role_id)
    ) == set(incoming)
    js("save.click()")
    wait(c, "save.textContent==='已保存'")
    assert set(
        next(r["permissions"] for r in bc.api("/api/roles", token) if r["id"] == role_id)
    ) == set(incoming + ["project:read"])
    clean()
    visit(c, "users-conflict", 0, "[data-ss-user]")
    js("hit('[data-edit-roles]');hit('[data-edit-role=viewer]')")
    user_id = js('Number(q("[data-edit-roles]").dataset.editRoles)')
    bc.api(f"/api/users/{user_id}/roles", token, "PUT", dict(roles=[], expected_roles=["editor"]))
    js("hit('#rm-save')")
    wait(c, "q('#rm-conflict:not([hidden])')&&!q('#rm-save').disabled")
    expect(
        "账号冲突未自动重提",
        "writes.length===1&&sent[0].expected_roles[0]==='editor'&&!q('[data-edit-role=editor]').checked&&q('[data-edit-role=viewer]').checked",
    )
    js("hit('#rm-save')")
    wait(
        c,
        "q('#roles-modal[hidden]')&&q('[data-edit-roles]').closest('tr').dataset.roles.includes('viewer')",
    )
    expect("复核后使用新基线", "writes.length===2&&sent[1].expected_roles.length===0")
    clean()
    visit(c, "paths", 2, "[data-rp-input]")
    expect("清理预览只请求一次", "reads.filter(x=>x==='/api/system/gc-preview').length===1")
    js("hit('[data-ss-locate=secrets]')")
    wait(c, "q('.parameter-index[open]')")
    expect(
        "服务配置直达",
        "qa('[data-parameter]').length===qa('[data-sv]').length&&!q('[data-sv-input]')",
    )
    snap("服务目录")
    js(
        "hit('.parameter-index [data-close]');set('[data-rp-input]','/draft/keep');hit('[data-settings-to=storage]')"
    )
    wait(c, "q('.ui-confirm:not([hidden])')")
    js("hit('[data-d-cancel]')")
    expect(
        "保留未保存路径",
        "q('[data-rp-input]').value==='/draft/keep'&&q('[data-ss-locate=drafts]').offsetWidth",
    )
    js("hit('[data-settings-to=storage]')")
    wait(c, "q('.ui-confirm:not([hidden])')")
    js("hit('[data-d-ok]')")
    wait(c, "q('[data-back-settings]')&&q('[data-storage-tab]')")
    js("hit('[data-back-settings]')")
    wait(c, "q('[data-rp-input]')")
    expect("确认放弃后返回原设置页", "q('[data-rp-input]').value!=='/draft/keep'&&!writes.length")
    clean()
    create_once(c, "backups")
    js("hit('.ss-selected [data-ss-verify]')")
    wait(c, "q('[data-ss-result] h3')")
    expect(
        "数据库快照不显示整站恢复命令",
        "!q('[data-ss-plan]')&&q('[data-ss-result]').textContent.includes('不能用来整站恢复')",
    )
    snap("数据库快照")
    js("""set('[data-ss-kind]','full');hit('[data-ss-verify="local.v2-sample"]')""")
    wait(c, "q('[data-ss-plan]')")
    js("hit('[data-ss-plan] summary')")
    expect(
        "已验完整备份离线步骤",
        "q('[data-ss-plan]').innerText.includes('restore data/backups/')&&q('[data-ss-plan]').innerText.includes('--yes')&&!q('[data-ss-plan] button')",
    )
    snap("离线恢复")
    bc.viewport(c, 390, 844)
    wait(c, "q('[data-ss-return]').offsetWidth")
    js("hit('[data-ss-return]')")
    expect(
        "校验结果回到原备份", "document.activeElement===q('.ss-selected [data-ss-verify]')&&fits()"
    )
    bc.viewport(c, 1440, 900)
    js("set('[data-ss-kind]','database')")
    expect("切换类型撤下恢复步骤", "!q('[data-ss-plan]')&&!q('.ss-selected')")
    js("fail='/api/system/backups';hit('[data-ss-refresh]')")
    wait(c, "q('[data-ss-message]').innerText.includes('重试')")
    expect("读取失败撤下旧恢复指令", "!q('[data-ss-plan]')&&q('[data-ss-create]').disabled")
    js("fail='';hit('[data-ss-refresh]')")
    wait(c, "q('[data-ss-verify]')")
    clean()
    visit(c, "events", 4, "[data-ss-event]")
    js('window.first=qa("[data-ss-event]").map(el=>el.dataset.ssEvent);hit("[data-ss-next]")')
    wait(c, "q('[data-ss-event]')&&!q('[data-ss-prev]').disabled")
    expect("两页回执无重复", "qa('[data-ss-event]').every(el=>!first.includes(el.dataset.ssEvent))")
    js("hit('[data-ss-prev]')")
    wait(c, "q('[data-ss-event]')")
    js("set('[data-ss-kind]','snapshot')")
    expect(
        "回执可查损坏及通过",
        "q('.ss-list').textContent.includes('校验未通过')&&q('.ss-list').textContent.includes('校验通过')",
    )
    js("fail='/api/system/operations';hit('[data-ss-source=config]')")
    wait(c, "q('[data-ss-message]').innerText.includes('读取失败')")
    expect("来源失败无旧行", "!q('[data-ss-event]')")
    js("fail='';hit('[data-ss-refresh]')")
    wait(c, "q('[data-ss-event]')")
    clean()
    for target, selector in [("workers", "#mc-conc-global"), ("policies", ".policy")]:
        js(f"hit('[data-settings-to={target}]')")
        wait(c, f"q('{selector}')&&q('[data-back-settings]')")
        js("hit('[data-back-settings]')")
        wait(c, "q('[data-ss-event]')")
        expect(
            "从配置返回日志原来源 " + target,
            "q('[data-ss-source=config]').getAttribute('aria-pressed')==='true'&&q('[data-ss-event]').innerText.includes('调用策略')&&!writes.length",
        )
    clean()
    pid = bc.api(
        "/api/projects", token, "POST", dict(name="系统设置演练", description="", tags=[])
    )["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", dict(title="关联演练"))["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    visit(c, "links", 2, "[data-rp-input]")
    for target, selector in [
        ("engines", ".mc-slot-table"),
        ("workers", "#mc-conc-global"),
        ("agents", ".ag-tools-table"),
        ("storage", "[data-storage-tab]"),
        ("monitor", "[data-run-link=back]"),
    ]:
        back = "[data-run-link=back]" if target == "monitor" else "[data-back-settings]"
        js(f"hit('[data-settings-to={target}]')")
        wait(c, f"q('{selector}')&&q('{back}')")
        js(f"hit('{back}')")
        wait(c, "q('#mc-runtime-paths')")
        expect(target + "双向定位", "!writes.length&&fits()")
    bc.viewport(c, 390, 844)
    wait(c, "q('.ss-jump').offsetWidth")
    js("hit('.ss-jump')")
    expect("手机工作区展开", "qa('[data-settings-to]').every(el=>el.offsetWidth)")
    clean()
    js(
        """(async()=>{window.testStore=(await import('/js/store.js')).store;testStore.permissions=testStore.permissions.filter(p=>p!=='system:config');reads=[]})()"""
    )
    for i, name in [(3, "备份恢复"), (4, "操作日志")]:
        js(f"""hit('.ss-page [data-sub="{i}"]')""")
        wait(c, f"q('#view-root').innerText.includes('{name}需要系统配置权限')")
        expect(
            "无授权不读" + name,
            "!q('[data-settings-to=storage],[data-ss-verify],[data-ss-event]')&&!reads.some(x=>/system[/](backups|operations)/.test(x))",
        )
    clean()
    print("系统设置专项通过")


def main(args):
    os.environ["FASTVIDEO_AUTO_START_WORKER"] = "0"
    os.environ["FASTVIDEO_ADMIN_PASSWORD"] = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="fv-settings-check-") as tmp:
        front = args.before
        if args.mutations:
            assert not args.before
            front = Path(tmp) / "web"
            shutil.copytree(bc.mc.H.FRONTEND, front)
        with bc.isolated_browser(SCRIPT, frontend=front) as (c, token), closing(c.s):
            seed(token, not args.before)
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            bc.viewport(c, 1440, 900)
            if args.screenshots:
                series(c, args.screenshots, bool(args.before))
            if not args.before:
                bc.viewport(c, 1440, 900)
                if args.mutations:
                    mutations(c, front)
                exercise(c, args.screenshots, token)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    if not __debug__:
        parser.error("不能关闭断言")
    main(parser.parse_args())
