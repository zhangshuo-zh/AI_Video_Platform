"""用隔离库和 Chromium 验证运营工具、权限降级、异步回执和移动端布局。

app/backend/.venv/bin/python tools/operations_browser_check.py
追加 --mutations 在副本中执行四个变异和一次最终复跑。--screens 另存代表画面。
不访问现役库，不运行 Worker，不发起生成任务。子进程只载入独立的测试环境。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
os.environ.update(
    FASTVIDEO_TEST_SKIP_ENV="1",
    FASTVIDEO_AUTO_START_WORKER="0",
    FASTVIDEO_ALLOW_MOCK="1",
)
import production_browser_check as bc  # noqa: E402 先设置隔离环境，再导入测试工具。

REC = (
    bc.FORM_RECORDER
    + r"""
window.errors=[];
addEventListener('error',e=>errors.push(String(e.message)));
addEventListener('unhandledrejection',e=>errors.push(String(e.reason)));
window.writes=[];
const rawFetch=fetch;
window.fetch=(url,opts={})=>{
 const path=new URL(url.url||url,location.href).pathname;
 if(!['GET','HEAD'].includes(opts.method||'GET')){
   window.writes.push([path,opts.method]);
   if(!/^\/api\/roles\/\d+\/permissions$/.test(path)) throw Error('不应写入 '+path);
 }
 if(window.denyModelReads && path.startsWith('/api/') && path!='/api/context')
   return Promise.resolve(new Response(JSON.stringify({detail:'隔离模型目录暂时不可用'}), {status:503,headers:{'Content-Type':'application/json'}}));
 return rawFetch(url,opts);
};
"""
)


def interactions(c, token, folder):
    results = {}

    def test(name, expr):
        ok = c.eval("Boolean(" + expr + ")")
        results[name] = bool(ok)
        print("PASS" if ok else "FAIL", name, flush=True)

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=10), (
            expr,
            c.eval("[location.hash,window.errors]"),
        )

    def show(page, sub, anchor):
        c.eval(
            f"(async()=>{{await (await import('/js/router.js')).renderView('{page}',{{sub:{sub},param:undefined}})}})()"
        )
        wait("!!q(" + json.dumps(anchor) + ")")

    def capture(name):
        if folder:
            bc.capture(c, folder, name)

    def key(name):
        vk = {"Enter": 13, "Escape": 27, "Tab": 9}[name]
        params = {
            "code": name, "key": name, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk
        }
        c.cmd(
            "Input.dispatchKeyEvent",
            type="keyDown",
            **params,
            **({"text": "\r"} if name == "Enter" else {}),
        )
        c.cmd("Input.dispatchKeyEvent", type="keyUp", **params)

    project = bc.api(
        "/api/projects",
        token,
        "POST",
        {"name": "云海工作室", "description": "", "tags": []},
    )["id"]
    ep = bc.api(
        f"/api/projects/{project}/episodes", token, "POST", {"title": "第一集"}
    )["id"]
    bc.api("/api/context", token, "PUT", {"project_id": project, "episode_id": ep})
    roles = {r["code"]: r for r in bc.api("/api/roles", token)}
    ed = roles["editor"]["id"]
    view = roles["viewer"]["id"]
    adm = roles["admin"]["id"]
    bc.viewport(c, 390, 844)
    c.cmd("Page.navigate", url=bc.BASE + "/#system-config/1")
    wait("!!document.querySelector('.perm-matrix')")
    print("browser", c.cmd("Browser.getVersion")["product"])
    test(
        "matrixFits",
        "q('.perm-matrix').parentElement.scrollWidth<=q('.perm-matrix').parentElement.clientWidth+1",
    )
    test(
        "matrixNames",
        "qa('.perm-matrix input').length>3 && qa('.perm-matrix input').every(el=>el.getAttribute('aria-label')?.length>3)",
    )
    test(
        "adminLocked",
        f"""!q('[data-save-role="{adm}"]') && qa('[data-role="{adm}"]').length>0 && qa('[data-role="{adm}"]').every(el=>el.disabled)""",
    )
    c.eval(f"""q('[data-jump-matrix="{view}"]').click()""")
    test("matrixFocus", f"""document.activeElement.dataset.role==='{view}'""")
    capture("matrix")
    # 编辑两个独立的主体验证只保存点击的列。只改变隔离版角色，不授权任何真实账号。
    code = "project:read"
    assert all(code in roles[k]["permissions"] for k in ("viewer", "editor"))
    c.eval(f"""q('[data-role="{view}"][data-perm="{code}"]').click();
      q('[data-role="{ed}"][data-perm="{code}"]').click();
      q('[data-save-role="{ed}"]').click()""")
    wait(f"""q('[data-save-role="{ed}"]')?.textContent==='已保存'""")

    test(
        "siblingDraft",
        f"""!q('[data-role="{view}"][data-perm="{code}"]').checked && !q('[data-role="{ed}"][data-perm="{code}"]').checked""",
    )
    test(
        "savedCount",
        f"""q('[data-count-for="{ed}"]')?.textContent==='{len(roles["editor"]["permissions"]) - 1}'""",
    )
    persisted = {r["code"]: r for r in bc.api("/api/roles", token)}
    test(
        "roleIsolation",
        str(
            set(persisted["editor"]["permissions"])
            == set(roles["editor"]["permissions"]) - {code}
            and roles["viewer"] == persisted["viewer"]
            and roles["admin"] == persisted["admin"]
        ).lower(),
    )
    c.eval(
        """(async()=>{window.appStore=(await import('/js/store.js')).store;window.fullPerm=[...appStore.permissions];appStore.permissions=fullPerm.filter(p=>p!=='user:write')})()"""
    )
    show("system-config", 1, ".perm-matrix")
    test("readOnlyRole", "!q('[data-save-role]') && !q('.perm-matrix input:enabled')")
    c.eval("appStore.permissions=fullPerm")
    show("system-config", 0, "[data-roles]")
    test(
        "accountProtected",
        "!q('[data-roles] button') && q('#nu-username') && q('[data-roles]').textContent.includes('受保护')",
    )
    show("system-config", 2, "#mc-secret-values [data-sv-edit]")
    test("noSecretBefore", "!q('[data-sv-input]')")
    c.eval("q('[data-sv-edit]').focus();q('[data-sv-edit]').click()")
    wait("!!q('dialog[open] [data-sv-input]')")
    test(
        "masked",
        "q('dialog [data-sv-input]').type==='password' && !q('dialog [data-sv-input]').value",
    )
    key("Escape")
    wait("!q('dialog[open] [data-sv-input]')")
    test(
        "secretFocus",
        "!q('[data-sv-input]') && document.activeElement.matches('[data-sv-edit]')",
    )
    show("models", 0, ".mc-strip")
    c.eval("q('.mh-disclose')?.focus()")
    key("Enter")
    wait("q('.mh-disclose')?.getAttribute('aria-expanded')==='true' && q('.mc-strip').getClientRects().length>0")
    test("overviewKeyboard", "document.activeElement===q('.mh-disclose')")
    c.eval("q('[data-stlink=engines] button')?.focus()")
    test("engineButtonFocus", "document.activeElement===q('[data-stlink=engines] button')")
    key("Enter")
    bc.wait_for(c, "!!q('.mc-slot-table')", timeout=1.5)
    test("engineKeyboard", "!!q('.mc-slot-table')")
    show("models", 1, "[data-open-empty]")
    c.eval("q('[data-open-empty]').click()")
    wait("!!q('.mc-slot-table tr.slot')")
    test(
        "engineFits",
        "q('.mc-slot-table').parentElement.scrollWidth<=q('.mc-slot-table').parentElement.clientWidth+1",
    )
    test(
        "engineNames",
        "['enabled','default'].every(name=>q('tr.slot [data-f='+name+']')?.getAttribute('aria-label'))",
    )
    c.eval("q('tr.slot').scrollIntoView({block:'center'})")
    capture("expanded")
    for width in [320, 834, 1280]:
        bc.viewport(c, width, 780)
        test(
            "expandedFits" + str(width),
            "q('.mc-slot-table').parentElement.scrollWidth<=q('.mc-slot-table').parentElement.clientWidth+1",
        )
    bc.viewport(c, 390, 844)
    c.eval("q('[data-eng-tab=catalog]').click()")
    test(
        "catalogFits",
        "q('.mc-adapter-table').offsetWidth>0 && q('.mc-adapter-table').parentElement.scrollWidth<=q('.mc-adapter-table').parentElement.clientWidth+1",
    )
    show("models", 2, ".policy")
    test(
        "policyFits",
        "q('.policy-table').parentElement.scrollWidth<=q('.policy-table').parentElement.clientWidth+1",
    )
    c.eval("q('.policy').scrollIntoView({block:'start'})")
    capture("policy")
    show("models", 3, "#mc-conc-global")
    test(
        "limitsNamed",
        "qa('.mc-conc-table input').length>1 && qa('.mc-conc-table input').every(x=>x.getAttribute('aria-label'))",
    )
    c.eval("q('.mc-conc-table').scrollIntoView({block:'center'})")
    capture("limits")
    show("models", 4, "#wb-plan")
    test(
        "emptyTrainingBlocked",
        "q('[data-op=train]').disabled && q('[data-op=check]').disabled && !q('[data-cloud]')?.value",
    )
    for idx in [1, 2, 3, 0]:
        c.eval(f"""q('[data-stage="{idx}"]').click()""")
        test(
            "trainingStage" + str(idx),
            f"""!q('[data-pane="{idx}"]').hidden && q('[data-stage="{idx}"]').getAttribute('aria-pressed')==='true'""",
        )
    show("agents", 1, ".ag-tools-table")
    # 通道探活与工具目录独立返回，须等两张真实表格齐备再量宽。
    wait("!!q('.ag-legs-table')")
    test(
        "agentFits",
        """['.ag-legs-table','.ag-tools-table'].every(sel=>q(sel).offsetWidth && q(sel).parentElement.scrollWidth<=q(sel).parentElement.clientWidth+1)""",
    )
    c.eval("window.denyModelReads=true")
    show("models", 1, ".empty-t")
    c.eval("window.denyModelReads=false")
    test(
        "modelFailureNavigation",
        "q('.empty-t').textContent.includes('读不到模型数据') && qa('.view.on [data-sub]').length===6",
    )
    test(
        "onlyRoleWrite",
        f"JSON.stringify(writes)===JSON.stringify([['/api/roles/{ed}/permissions','PUT']])",
    )
    test("noErrors", "errors.length===0")
    print(c.eval("[writes,errors]"))
    return results


SCRIPT = (
    bc.FORM_RECORDER
    + r"""
window.errors=[];window.denied=[];window.resources=[];window.delay=[];window.block=[];window.saved=[];
window.toastMessages=[];
addEventListener('error', e=>errors.push(String(e.message)));
addEventListener('unhandledrejection', e=>errors.push(String(e.reason)));
addEventListener('app:toast',e=>toastMessages.push(e.detail.text));
const raw=fetch;
const reply=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
window.fetch=async(url,opts={})=>{
 const path=new URL(url.url||url,location.href).pathname, method=opts.method||'GET';
 if(!path.startsWith('/api/'))return raw(url,opts);
 if(method!=='GET'){
    saved.push(path);
    if(path.startsWith('/api/roles/')||path.startsWith('/api/runtime-paths/')){
      if(window.postRule==='reject') return reply({detail:'模拟保存失败'},422);
      if(window.postRule==='delay') return new Promise(resolve=>delay.push(value=>resolve(reply(value))));
      if(window.postRule==='wrongRole')return reply({id:999,permissions:[]});
    }
    throw Error('隔离测试拒绝写入 '+path);
 }
 resources.push(path);
 if(block.includes(path))return reply({detail:'模拟中断'},503);
 if(window.fakePaths && path==='/api/runtime-paths')return reply({items:['A','B'].map(env_name=>({env_name,label:'测试路径 '+env_name,state:'ok',saved_value:'/old/'+env_name,effective:'/old/'+env_name,source:'web',locked:false}))});
 const r=await raw(url,opts);
 if(r.status===403)denied.push(path);
 return r;
};
window.refreshPage=async(page,sub)=>(await import('/js/router.js')).renderView(page,{sub,param:undefined});
"""
)


def session(name, role):
    from repositories.users import sessions, users
    from security import hash_password, new_session_token

    user = users.create(
        name, name, hash_password(secrets.token_urlsafe(20)), role_codes=[role]
    )
    token, digest = new_session_token()
    sessions.create(
        digest,
        user["id"],
        (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S"),
    )
    return token


def faults(c, token):
    from repositories.users import users

    roles = {r["code"]: r for r in bc.api("/api/roles", token)}
    editor, reader = roles["editor"], roles["viewer"]
    editor_id = editor["id"]
    read_token = session("audit.read", "viewer")
    regular = session("audit.member", "editor")
    # 身份来自独立库的真实认证接口，未更改内置 admin 的授权规则。
    users.set_role_permissions(reader["id"], reader["permissions"] + ["user:read"])
    result = {}

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=10), (
            expr,
            c.eval("[location.hash,errors]"),
        )

    def test(label, expr):
        result[label] = bool(c.eval("Boolean(" + expr + ")"))
        print("PASS" if result[label] else "FAIL", label, flush=True)

    def navigate(page, sub=0):
        c.eval(f"refreshPage('{page}',{sub})")

    def account(token):
        c.cmd(
            "Network.setCookie",
            name="fv_session",
            value=token,
            url=bc.BASE,
            path="/",
            httpOnly=True,
        )
        # 在浏览器中重新走实际的身份读取入口，保留同一 JS 上下文以验证旧数据不会复用。
        c.eval("appStore.loadMe().then(()=>true)")

    bc.viewport(c, 834, 1194)
    c.cmd("Page.navigate", url=bc.BASE + "/#system-config/2")
    wait("!!document.querySelector('#mc-secret-values') && !!q('#mc-runtime-paths')")
    c.eval(
        "(async()=>{window.appStore=(await import('/js/store.js')).store; window.fakePaths=true;})()"
    )
    navigate("system-config", 2)
    test("mockTwoPaths", "qa('[data-rp-input]').length===2")
    c.eval(
        "q('[data-rp-input=A]').value='/draft/A';q('[data-rp-input=B]').value='/draft/B';postRule='reject';q('[data-rp-save=A]').click()"
    )
    wait(
        "!q('[data-rp-save=A]').disabled && toastMessages.some(x=>x.includes('模拟保存失败'))"
    )
    test(
        "pathFailure",
        "q('[data-rp-input=A]').value==='/draft/A' && q('[data-rp-input=B]').value==='/draft/B' && q('[data-rp=A] code').innerText==='/old/A'",
    )
    c.eval(
        """postRule='delay';q('[data-rp-save=A]').click();q('[data-rp-save=A]').click();q('[data-rp-input=A]').value='/draft/next';"""
    )
    wait("delay.length===1")
    c.eval(
        """delay.shift()({items:['A','B'].map(env_name=>({env_name,label:'测试路径 '+env_name,state:'ok',saved_value:'/saved/'+env_name,effective:'/saved/'+env_name,source:'web',locked:false}))})"""
    )
    wait("q('[data-rp=A] code').textContent==='/saved/A'")
    test(
        "pathDrafts",
        "q('[data-rp-input=B]').value==='/draft/B' && q('[data-rp-input=A]').value==='/draft/next' && saved.length===2",
    )
    def discard_paths():
        # 另起一个草稿，前一断言的丢草稿变异也必须走相同的离开流程。
        c.eval("q('[data-rp-input=B]').value='/draft/leave'")
        c.eval("window.pendingRefresh=refreshPage('system-config',2);true")
        wait("!!q('.ui-confirm:not([hidden]) [data-d-ok]')")
        c.eval("q('[data-d-ok]').click();pendingRefresh")

    c.eval("block=['/api/secret-values'];")
    discard_paths()
    test(
        "noCachedSecrets",
        "!q('#mc-secret-values') && q('#mc-runtime-paths') && q('#mc-gc-cleaner') && q('.empty-t')?.textContent.includes('供应商密钥')",
    )
    c.eval(
        "q('[data-rp-input=B]').value='/draft/retry';resources=[];block=[];q('[data-retry]')?.click()"
    )
    bc.wait_for(c, "!!q('#mc-secret-values')", timeout=3)
    test(
        "retrySinglePanel",
        "!!q('#mc-secret-values') && resources.includes('/api/secret-values') && !resources.includes('/api/runtime-paths') && q('[data-rp-input=B]').value==='/draft/retry'",
    )
    c.eval("block=['/api/secret-values','/api/system/gc-preview']")
    discard_paths()
    wait("qa('[data-retry]').length===2 && !!q('[data-rp-input=B]')")
    c.eval("""q('[data-rp-input=B]').value='/draft/two';resources=[];
        window.retryGc=()=>q('[data-retry-section="废片清理预览"] [data-retry]');
        window.originalRetry=retryGc();originalRetry.click();originalRetry.click()""")
    wait("!!retryGc() && originalRetry!==retryGc() && !retryGc().disabled")
    c.eval("block=[];retryGc().click()")
    wait("!!q('#mc-gc-cleaner') && qa('[data-retry]').length===1")
    c.eval("q('[data-retry]').click()")
    wait("!!q('#mc-secret-values') && !q('[data-retry]')")
    test(
        "retryTwoPanels",
        """resources.filter(p=>p==='/api/system/gc-preview').length===2 &&
           resources.filter(p=>p==='/api/secret-values').length===1 &&
           !resources.includes('/api/runtime-paths') && q('[data-rp-input=B]').value==='/draft/two'""",
    )
    # 前两次已走放弃提示，这次先还原已验过的路径草稿，单独检查密钥弹窗的卸载。
    c.eval("q('[data-rp-input=B]').value=q('[data-rp-input=B]').defaultValue")
    c.eval("q('[data-sv-edit]').click()")
    wait("!!q('dialog[open] [data-sv-input]')")
    navigate("system-config", 1)
    test("dialogDiscarded", "!q('[data-sv-input]') && !!q('.perm-matrix')")
    if c.eval("!!q('[data-sv-input]')"):
        c.eval("q('dialog [data-act=cancel]').click()")
    c.eval(f"""window.role={editor_id};window.roleCount={len(editor["permissions"])};window.roleBtn=()=>q('[data-save-role="{editor_id}"]');window.roleInput=()=>q('[data-role="{editor_id}"][data-perm="project:read"]');
      postRule='reject';roleInput().click();roleBtn().click();""")
    wait("!roleBtn().disabled")
    test(
        "roleFailure",
        """!roleInput().checked && roleInput().defaultChecked && roleBtn().textContent==='保存' &&
      Number(q('[data-count-for="'+role+'"]')?.textContent)===roleCount""",
    )
    c.eval("postRule='wrongRole';roleBtn().click()")
    wait("!roleBtn().disabled")
    test(
        "wrongRoleRejected",
        "roleBtn().textContent==='保存' && toastMessages.some(x=>x.includes('角色回执不匹配'))",
    )
    c.eval("postRule='delay';roleBtn().click();roleBtn().click();roleInput().click()")
    wait("delay.length===1")
    c.eval("delay.shift()({id:role,permissions:[]})")
    wait("!roleBtn().disabled")
    test(
        "editsInFlight",
        "roleInput().checked && !roleInput().defaultChecked && roleBtn().textContent==='保存'",
    )
    c.eval("postRule='delay';roleBtn().click()")
    wait("delay.length===1")
    account(read_token)
    c.eval("toastMessages=[];delay.shift()({id:role,permissions:['project:read']})")
    wait("!roleBtn().disabled")
    test(
        "lateReplyIgnored",
        "!roleInput().defaultChecked && !toastMessages.includes('角色权限已保存')",
    )
    navigate("system-config", 1)
    test(
        "readOnlySession",
        "appStore.user.username==='audit.read' && appStore.can('user:read') && !appStore.can('user:write') && !appStore.can('system:config') && qa('.perm-matrix input').length>0 && !q('.perm-matrix input:not(:disabled)') && !q('[data-save-role]')",
    )
    navigate("system-config", 0)
    test(
        "restrictedUserList",
        "!q('#nu-username') && !q('[data-roles] button') && !q('#view-root').innerText.includes('superadmin')",
    )
    c.eval("resources=[]; fakePaths=false")
    navigate("system-config", 2)
    test(
        "accessDeniedNoCache",
        "q('#view-root').innerText.includes('参数管理需要系统配置权限') && !q('#mc-runtime-paths,#mc-secret-values,#mc-gc-cleaner') && !resources.includes('/api/secret-values') && !resources.includes('/api/runtime-paths') && !resources.includes('/api/system/gc-preview')",
    )
    account(regular)
    navigate("agents")
    test(
        "emptyProject",
        "q('#view-root').innerText.includes('还没有项目') && !q('[data-ag-submit]')",
    )
    navigate("models", 4)
    test(
        "modelsDenied",
        "!q('#wb-panel') && !q('#mc-add') && !appStore.can('system:config')",
    )
    test(
        "noUnexpectedRequests",
        "saved.every(x=>x.startsWith('/api/runtime-paths/')||x.startsWith('/api/roles/')) && errors.length===0",
    )
    for path in ("/api/runtime-paths", "/api/secret-values", "/api/system/gc-preview"):
        try:
            bc.api(path, read_token)
            result[path] = False
        except HTTPError as e:
            result[path] = e.code == 403
    return result


MUTATIONS = [
    (
        "system-roles.js",
        "saved?.id !== roleId || !Array.isArray(saved.permissions)",
        "!Array.isArray(saved.permissions)",
        "wrongRoleRejected",
    ),
    (
        "system-roles.js",
        "if (!active()) return;\n        if (!ok)",
        "if (!btn.isConnected) return;\n        if (!ok)",
        "lateReplyIgnored",
    ),
    (
        "system-runtime.js",
        "if (drafts.has(field.dataset.rpInput)) field.value",
        "if (false) field.value",
        "pathDrafts",
    ),
    # 只撤销一次性前端副本中的展示条件。服务端始终保留权限和真实拒绝。
    (
        "system-runtime.js",
        "if (!store.can('system:config')) {",
        "if (false) {",
        "accessDeniedNoCache",
    ),
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def mutations(src):
    for filename, old, new, expected in MUTATIONS:
        rel = Path("js/views") / filename
        original = src / rel
        before = digest(original)
        with tempfile.TemporaryDirectory(prefix="ops-feedback-") as t:
            copy = Path(t) / "frontend"
            shutil.copytree(src, copy)
            changed = copy / rel
            text = changed.read_text()
            assert text.count(old) == 1, (filename, old)
            changed.write_text(text.replace(old, new))
            assert old not in changed.read_text() and new in changed.read_text()
            subprocess.run(["node", "--check", changed], check=True)
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    Path(__file__).resolve(),
                    "--case",
                    "faults",
                    "--frontend",
                    copy,
                ],
                text=True,
                capture_output=True,
                check=False,
                timeout=160,
            )
            assert (
                result.returncode == 1
                and "FAIL " + expected in result.stdout.splitlines()
            ), (result.stdout, result.stderr)
            report = json.loads(result.stdout.splitlines()[-1])
            assert [k for k, v in report.items() if not v] == [expected], report
            print(
                "DETECTED",
                expected,
                [k for k, v in report.items() if not v],
                flush=True,
            )
        assert digest(original) == before


def run_case(case, src, screens):
    cmd = [
        sys.executable,
        "-B",
        str(Path(__file__).resolve()),
        "--case",
        case,
        "--frontend",
        str(src),
    ]
    if screens and case == "interactions":
        cmd.extend(["--screens", str(screens)])
    subprocess.run(cmd, check=True, timeout=160)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=ROOT / "app/frontend")
    parser.add_argument("--screens", type=Path)
    parser.add_argument(
        "--mutations",
        action="store_true",
        help="完整交互和权限验证后检测临时副本中的变异并复跑",
    )
    parser.add_argument(
        "--case", choices=["all", "interactions", "faults"], default="all"
    )
    args = parser.parse_args()
    if args.mutations and args.case != "all":
        parser.error("--mutations 要求执行完整套件")
    if not __debug__:
        parser.error("禁止关闭断言")
    src = args.frontend.resolve(strict=True)
    if args.case == "all":
        # 后端导入时会记住本次数据库和目录，场景间必须用单独进程重建。
        run_case("interactions", src, args.screens)
        run_case("faults", src, None)
        if args.mutations:
            mutations(src)
            run_case("faults", src, None)
        return 0
    interaction = args.case == "interactions"
    with bc.isolated_browser(REC if interaction else SCRIPT, frontend=src) as (
        c,
        token,
    ):
        results = (
            interactions(c, token, args.screens) if interaction else faults(c, token)
        )
    print(args.case, f"{sum(results.values())}/{len(results)}")
    print(json.dumps(results))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
