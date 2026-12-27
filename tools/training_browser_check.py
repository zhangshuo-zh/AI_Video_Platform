"""Browser regression for the model center's training/storage tabs, isolated DB only."""
import json
import os
import time
import sys
import shutil

import asset_detail_triage_browser_check as A
import proto_cdp_check as P
import _harness as H


def main():
    os.environ['FASTVIDEO_AI_HOME'] = str(A.TMP / 'isolated')
    os.environ['FASTVIDEO_CONTROLNET_DIR'] = str(A.TMP / 'absent-controlnet')
    for key in ('IPADAPTER', 'CLIP_VISION'):
        os.environ[f'FASTVIDEO_{key}_DIR'] = str(A.TMP / 'absent-controlnet')
    os.environ['FASTVIDEO_SD_SCRIPTS'] = str(A.TMP / 'missing')
    os.environ['FASTVIDEO_DOWNLOAD_DIR'] = str(A.TMP / 'download')
    A.prepare_env()
    from PIL import Image
    from db import get_conn
    from repositories.content import assets
    from repositories.projects import projects
    from security import new_session_token

    uid = A._admin_id()
    token, token_hash = new_session_token()
    A.mint_admin_session(token_hash, uid)
    pid = projects.create('雨夜训练测试', '', [], uid)['id']
    projects.mark_opened(pid)
    aid = assets.create(pid, 'character', '阿雨', '', '', [])['id']
    paths = [f'{aid}/{i}.png' for i in range(2)]
    for i, name in enumerate(paths):
        f = A.TMP / 'files' / name
        f.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (256, 256), (35, 67, 128+i)).save(f)
    with get_conn() as c:
        c.execute('UPDATE asset SET ref_images=?, appearance_attrs=? WHERE id=?',
                  (json.dumps(paths), json.dumps(dict(outfit='青色长衣', accessories='左腰佩玉、右腰佩剑')), aid))
    import jobfiles
    from repositories.jobs import jobs
    from services.training_pkg import lora_audit
    from services.training_pkg.lora_compare import output_names

    def trial(blocked):
        digest = ('a' if blocked else 'b')*64
        common = dict(project_id=pid, execution_mode='local', capability='image', kind='image',
                      model_code='sdxl', created_by=uid)
        jid = jobs.create(dict(common, provider_code='sd-scripts', prompt_snapshot='样例'))['id']
        samples = [dict(asset=aid, caption=v, ref=paths[0]) for v in lora_audit.VIEWS]
        spec = dict(model='f'*64, samples=samples)
        cid = jobs.create(dict(common, provider_code='lora-compare', source_version=f'{jid}:{digest}',
                               params=dict(audit=dict(spec=spec))))['id']
        rows = [dict(view=v, dimensions=dict.fromkeys(lora_audit.FIELDS, 'match'),
                     train_mae=30, other_mae=22, pair_mae=15) for v in lora_audit.VIEWS]
        if blocked:
            rows[1]['dimensions']['prop'] = 'mismatch'
        report = dict(version=1, model='测试', rows=rows, flags=lora_audit.flags(rows, True))
        results = []
        for name in output_names(True):
            dest = jobfiles.JOBS_DIR / str(cid) / 'outputs' / (name+'.png')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(A.TMP / 'files' / paths[0], dest)
            results.append(jobfiles.relative(dest))
        with get_conn() as c:
            c.execute("UPDATE job SET status='succeeded', resources_json=? WHERE id=?",
                      (json.dumps(dict(lora_sha256=digest)), jid))
            c.execute("UPDATE job SET status='succeeded', resources_json=?,result_paths_json=? WHERE id=?",
                      (json.dumps(dict(audit=report)), json.dumps(results), cid))
            c.execute("INSERT INTO training_review(job_id,digest,name,actor,comparison_job_id) VALUES(?,?,?,?,?)",
                      (jid, digest, f'trial-{jid}.safetensors', uid, cid))
        return jid

    blocked, ready = trial(True), trial(False)
    frontend = None
    if any(v.startswith('--mutation') for v in sys.argv):
        frontend = A.TMP / 'frontend'
        shutil.copytree(H.FRONTEND, frontend)
        target = frontend / 'js/views/models/training.js'
        if '--mutation-hand' in sys.argv:
            target = frontend / 'js/hand-quality.js'
            old, new, _ = MUTATIONS[15]
        elif '--mutation-holder' in sys.argv:
            target = target.with_name('training-motion.js')
            old, new, _ = MUTATIONS[14]
        elif '--mutation-atlas' in sys.argv:
            target = target.with_name('training-atlas.js')
            old, new, _ = MUTATIONS[13]
        elif '--mutation-views' in sys.argv:
            target = target.with_name('training-motion.js')
            old, new, _ = MUTATIONS[12]
        elif '--mutation-raster' in sys.argv:
            target = target.with_name('training-motion.js')
            old, new, _ = MUTATIONS[11]
        elif '--mutation-auto' in sys.argv:
            target = target.with_name('training-motion.js')
            old, new, _ = MUTATIONS[10]
        elif '--mutation-motion' in sys.argv:
            target = target.with_name('training-motion.js')
            old, new, _ = MUTATIONS[9]
        elif '--mutation-layers' in sys.argv:
            target = target.with_name('training-fit.js')
            old, new, _ = MUTATIONS[8]
        elif '--mutation-fit' in sys.argv:
            target = target.with_name('training-fit.js')
            old, new, _ = MUTATIONS[7]
        elif '--mutation-repair' in sys.argv:
            target = target.with_name('training-repair.js')
            old, new, _ = MUTATIONS[6]
        elif '--mutation-identity' in sys.argv:
            target = target.with_name('training-identity.js')
            old, new, _ = MUTATIONS[5]
        elif '--mutation-pose' in sys.argv:
            target = target.with_name('training-fill.js')
            old, new, _ = MUTATIONS[4]
        elif '--mutation-fill' in sys.argv:
            target = target.with_name('training-fill.js')
            old, new, _ = MUTATIONS[3]
        elif '--mutation-weight' in sys.argv:
            target = target.with_name('training-diagnosis.js')
            old, new, _ = MUTATIONS[2]
        else:
            target = target.with_name('training-results.js' if '--mutation-release' in sys.argv else 'training-studio.js')
            old, new, _ = MUTATIONS[int('--mutation-release' in sys.argv)]
        source = target.read_text()
        assert source.count(old) == 1
        target.write_text(source.replace(old, new))
    proc = H.start_service(A.PORT, frontend=frontend)
    chrome = None
    results = []

    def check(label, value):
        print(('  OK  ' if value else '  FAIL ') + label, flush=True)
        results.append(bool(value))

    try:
        H.wait_http(A.BASE + '/api/health')
        chrome, cdp = P.launch_browser()
        for part in ('Page', 'Network', 'Runtime'):
            cdp.cmd(part + '.enable')
        cdp.cmd('Page.addScriptToEvaluateOnNewDocument', source=A.COLLECT_ERRORS)
        cdp.cmd('Network.setCookie', name='fv_session', value=token, url=A.BASE, path='/', httpOnly=True)
        A.go(cdp, A.BASE + '/#models/4')
        if not A.wait_css(cdp, '#wb-plan'):
            raise AssertionError(cdp.eval('document.body.innerText.slice(-450)'))
        check('两个项目样本', cdp.eval("document.querySelectorAll('[data-img]').length===2"))
        if os.environ.get('FV_TEST_ANATOMY'):
            from prop_motion_browser import check_anatomy
            check_anatomy(cdp, check, os.environ['FV_TEST_ANATOMY'])
        cdp.eval("document.querySelector('[name=name]').value='rain';document.querySelector('[data-img]').click()")
        check('单图禁止检查', cdp.eval("document.querySelector('[data-op=check]').disabled"))
        cdp.eval("document.querySelectorAll('[data-img]')[1].click()")
        check('两图可以检查', cdp.eval("!document.querySelector('[data-op=check]').disabled"))
        cdp.eval("document.querySelector('[data-op=check]').click()")
        for _ in range(40):
            if cdp.eval("document.querySelector('#wb-confirm').textContent.length>0"):
                break
            time.sleep(.1)
        check('缺少环境仍可验图', cdp.eval("document.querySelector('#wb-confirm').textContent.includes('2 张图片通过校验')"))
        check('缺少环境禁止训练', cdp.eval("document.querySelector('[data-op=train]').disabled"))
        cdp.eval("""const hold=document.querySelector('[data-wb-view]');hold.value='正面';
                  hold.dispatchEvent(new Event('input',{bubbles:true}))""")
        check('标记留出自动退出训练', cdp.eval("""document.querySelector('[data-img]').disabled &&
              !document.querySelector('[data-img]').checked && document.querySelector('#wb-count').textContent==='已选 1 张'"""))
        cdp.eval("""const rep=document.querySelectorAll('[data-repeat]')[1];
                  rep.value='3';rep.dispatchEvent(new Event('input',{bubbles:true}));
                  document.querySelector('[data-stage="1"]').click();
                  document.querySelector('[data-op=diagnose]').click()""")
        if not A.wait_css(cdp, '[data-diag-count]'):
            raise AssertionError(cdp.eval("document.querySelector('#wb-diag-note').textContent"))
        check('诊断不计留出且使用每轮次数', cdp.eval("""document.querySelector('[data-diag-count]').textContent
              .includes('1 个来源 · 1 张 · 每轮 3 次')"""))
        check('按角色方向核对配饰设定', cdp.eval("""document.querySelector('#wb-report').textContent.includes('左腰佩玉、右腰佩剑')
              && document.querySelector('#wb-report .wb-warning').textContent.includes('画面中的左右应互换')"""))
        check('跨组相近仅提醒', cdp.eval("""document.querySelector('#wb-report').textContent.includes('跨训练和留出') &&
              document.querySelectorAll('[data-img]:checked').length===1"""))
        cdp.eval("""const angle=document.querySelectorAll('[data-tag=view]')[1]; angle.value='背面';
                  angle.dispatchEvent(new Event('input',{bubbles:true}));
                  document.querySelector('[data-op=diagnose]').click()""")
        for _ in range(45):
            if cdp.eval("document.querySelector('#wb-report').textContent.includes('背面　1 / ')"):
                break
            time.sleep(.1)
        check('校正视角重新统计', cdp.eval("document.querySelector('#wb-report').textContent.includes('背面　1 / ')"))
        check('补图主参考排除留出图', cdp.eval("document.querySelector('#wb-anchor').options.length===1"))
        check('姿态控制默认关闭', cdp.eval("""document.querySelector('#wb-pose').value==='none' &&
              document.querySelector('#wb-depth-box').hidden && !document.querySelector('#wb-upload').disabled"""))
        cdp.eval("""const poseMode=mode=>{
            const input=document.querySelector('#wb-pose');input.value=mode;
            input.dispatchEvent(new Event('input',{bubbles:true}));};
            const checkedSlots=()=>Array.from(document.querySelectorAll('[data-slot]:checked'),e=>e.dataset.slot).join(',');
            const prevSlots=checkedSlots();poseMode('openpose');""")
        check('明确主参考补图不加载角色权重', cdp.eval("""document.querySelector('#wb-pose-help').textContent.includes('不加载角色 LoRA')"""))
        check('缺权重提示文件名并拦截生成', cdp.eval("""document.querySelector('[data-op=fill-queue]').disabled &&
              document.querySelector('#wb-pose-help').textContent.includes('xinsir-union-sdxl-promax.safetensors')"""))
        check('骨架模式只提交左右侧身', cdp.eval("""checkedSlots()==='left,right' &&
              document.querySelector('[data-slot=correct]').closest('label').hidden &&
              document.querySelector('#wb-upload').disabled && document.querySelector('#wb-depth-box').hidden"""))
        weights=A.TMP/'absent-controlnet'/'xinsir-union-sdxl-promax.safetensors'
        weights.parent.mkdir(exist_ok=True)
        for name in [weights.name,'clip_vision_h.safetensors','ip-adapter-plus_sdxl_vit-h.safetensors']:
            (weights.parent/name).write_bytes(b'isolated-test-only')
        cdp.eval("""document.querySelector('[data-op=diagnose]').click()""")
        for _ in range(50):
            if cdp.eval("document.querySelector('#wb-pose') && !document.querySelector('#wb-pose-help .wb-warning')"):
                break
            time.sleep(.1)
        cdp.eval("""poseMode('combined');const depthInput=document.querySelector('#wb-depth');
             const transfer=new DataTransfer();transfer.items.add(new File(['x'],'left.png',{type:'image/png'}));
             depthInput.files=transfer.files;""")
        check('深度图一次只配一个方向', cdp.eval("""checkedSlots()==='left' && depthInput.files.length===1 && !document.querySelector('[data-op=fill-queue]').disabled &&
             !document.querySelector('#wb-depth-box').hidden && document.querySelector('#wb-depth-label').textContent.includes('左')"""))
        cdp.eval("""const setRef=(id,value)=>{
              const el=document.querySelector('#wb-'+id);el.value=value;
              el.dispatchEvent(new Event('input',{bubbles:true}));
            }, ip=id=>document.querySelector('#wb-'+id);
            setRef('identity','face')""")
        cdp.eval("""ip('attrs').click();setRef('identity','light')""")
        check('开启属性拆分时排除自由提示', cdp.eval("""ip('prompt').disabled &&
             !document.querySelector('.ls-attrs [data-fields]').hidden && ip('identity').value==='light'"""))
        cdp.eval("""ip('attrs').click();setRef('identity','face')""")
        check('关闭拆分恢复自由提示', cdp.eval("""!ip('prompt').disabled && document.querySelector('.ls-attrs [data-fields]').hidden"""))
        check('缺少 Face 权重时拦截该模式', cdp.eval("""ip('ip-warning').textContent.includes('plus-face') &&
              document.querySelector('[data-op=fill-queue]').disabled"""))
        cdp.eval("""setRef('identity','portrait')""")
        check('头部选图排除留出图及试验版', cdp.eval("""ip('portrait').options.length===2 &&
              ip('detail').options.length===2 && ip('adapter').disabled && ip('adapter').options.length===1"""))
        cdp.eval("""ip('sides').checked=true;document.querySelector('[data-op=fill-queue]').click()""")
        check('未选头部参考先提示', cdp.eval("""ip('fill-note').textContent.includes('头部训练图')"""))
        cdp.eval("""setRef('portrait',ip('portrait').options[1].value)""")
        check('不同部位不共用一张参考', cdp.eval("""ip('detail').options[1].disabled"""))
        check('切换身份模式保留朝向与深度文件', cdp.eval("""depthInput.files.length===1 &&
              checkedSlots()==='left' && ip('default-guide').hidden && ip('ip-warning').hidden &&
              !document.querySelector('[data-op=fill-queue]').disabled"""))
        # Forward the actual multipart request to the isolated API. The deliberately
        # invalid depth image must fail validation before it can enqueue a render.
        cdp.eval("""const origFetch=window.fetch;let identityPayload,identityCode;
              window.fetch=async(url,init)=>{
                const watched=String(url).endsWith('/supplements/depth');
                if(watched) identityPayload=JSON.parse(init.body.get('spec'));
                const result=await origFetch(url,init);
                if(watched) identityCode=result.status;
                return result;
              };
              setRef('identity','soft');
              document.querySelector('[data-op=fill-queue]').click()""")
        check('确认框列明身份强度与角色权重', cdp.eval("""document.querySelector('[data-d-body]')?.textContent.includes('0.25') &&
              document.querySelector('[data-d-body]').textContent.includes('不加载 LoRA')"""))
        cdp.eval("document.querySelector('[data-d-ok]')?.click()")
        for _ in range(50):
            if cdp.eval("Boolean(identityCode && !ip('fill-note').textContent.includes('正在'))"):
                break
            time.sleep(.1)
        check('身份与姿态同时提交且无效深度被拒', cdp.eval("""identityCode===409 && identityPayload.pose==='combined' &&
              identityPayload.identity.mode==='soft' && identityPayload.identity.portrait===ip('portrait').value &&
              identityPayload.identity.detail===null && identityPayload.identity.lora_job_id===null &&
              identityPayload.slots.join(',')==='left' && !document.querySelector('[data-candidate]')"""))
        cdp.eval("window.fetch=origFetch")
        cdp.eval("""setRef('identity','');ip('sides').checked=false""")
        check('关闭身份恢复图生图', cdp.eval("""ip('identity-options').hidden && !ip('default-guide').hidden"""))
        cdp.eval("""document.querySelector('[data-slot=right]').click()""")
        check('换方向后清除旧深度图', cdp.eval("""checkedSlots()==='right' && depthInput.files.length===0 &&
             document.querySelector('#wb-depth-label').textContent.includes('右')"""))
        cdp.eval("""depthInput.value='';document.querySelector('#wb-sides').checked=true; document.querySelector('[data-op=fill-queue]').click()""")
        check('缺少深度图不提交', cdp.eval("document.querySelector('#wb-fill-note').textContent.includes('深度图')"))
        cdp.eval("""document.querySelector('#wb-sides').checked=false;
             document.querySelector('[data-slot=left]').click(); poseMode('none');""")
        check('关闭控制恢复常规补图', cdp.eval("""!document.querySelector('[data-slot=correct]').closest('label').hidden &&
             !document.querySelector('#wb-upload').disabled && checkedSlots().includes('left') &&
             checkedSlots()===prevSlots"""))
        cdp.eval("""document.querySelector('[data-slot=correct]').click()""")
        check('正面修正独立提交', cdp.eval("document.querySelectorAll('[data-slot]:checked').length===1"))
        cdp.eval("""document.querySelector('[data-slot=left]').click();
                    document.querySelector('[data-op=fill-queue]').click()""")
        check('方向未确认拦截生成', cdp.eval("document.querySelector('#wb-fill-note').textContent.includes('核对')"))
        # Exercise the actual multipart upload and persisted review on an isolated asset.
        def upload(color):
            cdp.eval("""(async()=>{
              const canvas=document.createElement('canvas');
              canvas.width=canvas.height=320;
              const ctx=canvas.getContext('2d');
              ctx.fillStyle='%s';ctx.fillRect(0,0,320,320);
              if(ctx.fillStyle==='#ff0000'){
                ctx.fillStyle='rgb(190,120,93)';ctx.fillRect(219,70,16,140);
                ctx.fillStyle='rgb(26,88,59)';ctx.fillRect(257,70,20,140);
              }
              const file=new File([await new Promise(done=>canvas.toBlob(done))],'test.png',{type:'image/png'});
              const dt=new DataTransfer();dt.items.add(file);
              document.querySelector('#wb-upload').files=dt.files;
              document.querySelector('#wb-sides').checked=true;
              document.querySelector('[data-op=fill-upload]').click();
            })()""" % color)
            if not A.wait_css(cdp, '[data-criterion]'):
                raise AssertionError(cdp.eval("document.querySelector('#wb-note').textContent"))
        upload('red')
        check('待审候选不进训练集', cdp.eval("document.querySelectorAll('[data-img]').length===2"))
        check('未核对四项禁止选入', cdp.eval("document.querySelector('[data-op=fill-approve]').disabled"))
        cdp.eval("""window.rp=s=>document.querySelector('[data-candidate] '+s);
          rp('.wb-repair').open=true;""")
        for _ in range(70):
            if cdp.eval("rp('[data-board=target] img').naturalWidth===320"):
                break
            time.sleep(.1)
        check('局部修复按原图像素框选', cdp.eval("""(()=>{
          const svg=rp('[data-board=target] svg'), r=svg.getBoundingClientRect();
          const drag=(event,x,y)=>svg.dispatchEvent(new PointerEvent(event,{bubbles:true,
            clientX:r.left+r.width*(x+.5)/320,clientY:r.top+r.height*(y+.5)/320}));
          drag('pointerdown',20,30);drag('pointermove',70,90);drag('pointerup',70,90);
          return rp('[data-points]').value==='20,30 70,90';
        })()"""))
        cdp.eval("""const refField=rp('[data-reference]');
          refField.value='@current';refField.dispatchEvent(new Event('change'));
          const guideShape=rp('[data-board=guide] select');guideShape.value='polygon';guideShape.dispatchEvent(new Event('change'));
          const pointField=rp('[data-board=guide] [data-points]');
          pointField.value='30,40 85,40 85,120 32,100';pointField.dispatchEvent(new Event('input',{bubbles:true}));
          rp('[data-op=fill-repair-preview]').click()""")
        check('参考描边与接缝预览', A.wait_css(cdp,'[data-preview] img') and cdp.eval("""rp('[data-lock]').checked &&
            document.querySelectorAll('[data-preview] img').length===2 && rp('[data-board=guide] polygon').getAttribute('points').includes('85,120')"""))
        check('切换参考清除旧坐标和预览', cdp.eval("""(()=>{
            refField.selectedIndex=0;refField.dispatchEvent(new Event('change'));
            return pointField.value==='' && !rp('[data-preview] img') && rp('[data-board=guide]').hidden;
        })()"""))
        cdp.eval("""window.fitChange=(s,v)=>{
          const el=rp(s); el.value=v; el.dispatchEvent(new Event('input',{bubbles:true}));
          el.dispatchEvent(new Event('change',{bubbles:true}));
        };
        fitChange('[data-reference]',refField.options[2].value);
        fitChange('[data-fit-mode]','corners');
        fitChange('[data-board=target] [data-points]','30,20 100,26 89,106 37,99');
        fitChange('[data-board=guide] [data-points]','20,20 130,20 130,120 20,120');
        rp('[data-op=fill-repair-locate]').click()""")
        check('四角方案返回两个投影轮廓并允许提交', A.wait_css(cdp,'[data-overlay=shape]') and cdp.eval("""
          document.querySelectorAll('[data-overlay=shape]').length===2 &&
          rp('[data-fit-info]').textContent.includes('四角透视') && !rp('[data-op=fill-repair-queue]').disabled &&
          document.querySelectorAll('[data-preview] img').length===2"""))
        check('手动遮挡保留框独立于目标轮廓', cdp.eval("""(()=>{
          const svg=rp('[data-board=target] svg'), b=svg.getBoundingClientRect();
          const drag=(event,x,y)=>svg.dispatchEvent(new PointerEvent(event,{bubbles:true,
            clientX:b.left+b.width*(x+.5)/320,clientY:b.top+b.height*(y+.5)/320}));
          rp('[data-shield]').click();
          drag('pointerdown',45,45);drag('pointermove',59,70);drag('pointerup',59,70);
          return rp('[data-overlay=manual]').getAttribute('points')==='45,45 59,45 59,70 45,70' &&
             rp('[data-points]').value.startsWith('30,20') && !rp('[data-preview] img') &&
             rp('[data-op=fill-repair-import]').disabled && rp('[data-op=fill-repair-queue]').disabled;
        })()"""))
        cdp.eval("rp('[data-op=fill-repair-preview]').click()")
        check('预览核对遮挡的原图像素数', A.wait_css(cdp,'[data-preview] p') and
              cdp.eval("rp('[data-preview] p').textContent.includes('390')"))
        check('旧透视选区变更后阻止生成与导入', cdp.eval("""(()=>{
          fitChange('[data-board=guide] [data-points]','15,30 125,20 110,100 20,117');
          return !rp('[data-overlay=shape]') && rp('[data-op=fill-repair-queue]').disabled &&
              rp('[data-op=fill-repair-import]').disabled && !rp('[data-preview] img');
        })()"""))
        check('换用轴线清空旧保护并提示划线方向',cdp.eval("""(()=>{
          fitChange('[data-fit-mode]','sword');
          return !rp('[data-overlay=manual]') && !rp('[data-points]').value &&
            rp('[data-target]').value==='sword' && rp('[data-fit-help]').textContent.includes('剑鞘末端');
        })()"""))
        cdp.eval("""fitChange('[data-board=target] [data-points]','180,45 121,266');
          fitChange('[data-board=guide] [data-points]','181,45 121,260');
          rp('[data-op=fill-repair-locate]').click()""")
        for _ in range(80):
            if cdp.eval("rp('[data-fill-status]').textContent.includes('剑鞘')"):
                break
            time.sleep(.05)
        check('纯色图不猜剑格',cdp.eval("""rp('[data-fill-status]').textContent.includes('剑鞘') &&
           !rp('[data-overlay=shape]')"""))
        cdp.eval("""fitChange('[data-fit-mode]','part');
          fitChange('[data-part-name]','青玉剑');
          fitChange('[data-board=guide] [data-points]','30,40 123,40 123,144 30,144');
          fitChange('[data-contour]','31,41 122,41 121,143 31,143');
          rp('[data-op=fill-repair-template]').click()""")
        if not A.wait_css(cdp,'[data-preset] option:nth-child(2)'):
            raise AssertionError(cdp.eval("rp('[data-fill-status]').textContent"))
        check('短片跟踪只提供可用部件且未选视频禁止执行', cdp.eval('''rp('.wb-motion [data-mv-template]').selectedOptions[0].textContent.includes('青玉剑')
              && rp('[data-mv-component]').options.length===1 && rp('[data-op=fill-track]').disabled'''))
        if '--motion-video' in sys.argv:
            from prop_motion_browser import check_video
            check_video(cdp, A.TMP, check)
        check('已登记部件自动回填并锁定',cdp.eval("""rp('[data-preset]').value!=='' &&
          rp('[data-fit-mode]').value==='part' && rp('[data-lock]').checked && rp('[data-lock]').disabled &&
          rp('[data-contour]').value.endsWith('31,143') && rp('[data-overlay=contour]')!==null"""))
        cdp.eval("""fitChange('[data-board=target] [data-points]','200,95 295,95 295,185 200,185');
          fitChange('[data-span-start]','12');
          rp('[data-layers]').open=true;
          window.markPart=(kind,x,y)=>{
            const svg=rp('[data-board=target] svg'),r=svg.getBoundingClientRect();
            rp('[data-pen='+kind+']').click();
            svg.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,
              clientX:r.left+r.width*(x+.5)/320,clientY:r.top+r.height*(y+.5)/320}));
          };""")
        if not A.wait_css(cdp,'[data-board=target] svg[viewBox]'):
            raise AssertionError('重载模板后待修图未显示')
        cdp.eval("""markPart('hands',225,138);markPart('sleeves',267,140);""")
        check('点选前景保留四角',cdp.eval("""rp('[data-board=target] [data-points]').value.endsWith('200,185') &&
          !!rp('[data-layer-seed=hands]') && rp('[data-seed]').value==='42' && !!rp('[data-layer-seed=sleeves]') && rp('[data-op=fill-repair-import]').disabled"""))
        cdp.eval("rp('[data-op=fill-repair-locate]').click()")
        if not A.wait_css(cdp,'[data-preview] figure:nth-child(3)'):
            raise AssertionError(cdp.eval("rp('[data-fill-status]').textContent"))
        check('分层预览分别报告手指与袖口像素',cdp.eval("""rp('[data-preview]').textContent.includes('红色手指 1638 px') &&
              rp('[data-preview]').textContent.includes('蓝色衣袖 2002 px') &&
              rp('[data-part-locked]')?.textContent.includes('参考锁定') &&
              rp('[data-fit-info]').textContent.includes('第 1 版') && !rp('[data-op=fill-repair-import]').disabled"""))
        check('撤销前景使旧方案失效',cdp.eval("""(()=>{
          rp('[data-point-back]').click();
          return !rp('[data-preview] img') && !!rp('[data-layer-seed=hands]') && !rp('[data-layer-seed=sleeves]') &&
            rp('[data-op=fill-repair-import]').disabled;
        })()"""))
        check('切换未登记部件清除旧轮廓和种子',cdp.eval("""(()=>{
          fitChange('[data-component]','sheath');
          return !rp('[data-contour]').value && !rp('[data-layer-seed]') &&
            !rp('[data-board=target] [data-points]').value && !rp('[data-board=guide] [data-points]').value &&
            rp('[data-part-info]').textContent.includes('尚未登记');
        })()"""))
        check('切回模板复用四角',cdp.eval("""(()=>{
          fitChange('[data-component]','hilt');
          return rp('[data-contour]').value.endsWith('31,143') && rp('[data-board=guide] input').value.startsWith('30,40');
        })()"""))

        if '--motion-video' in sys.argv:
            from prop_motion_browser import check_auto
            check_auto(cdp, A.TMP, check)
            from prop_motion_browser import check_atlas
            check_atlas(cdp, A.TMP, check, aid)
        cdp.eval("""fitChange('[data-fit-mode]','');fitChange('[data-reference]','');
          fitChange('[data-board=target] [data-points]','20,30 70,90')""")

        cdp.eval("""(async()=>{
          const canvas=document.createElement('canvas');canvas.width=canvas.height=320;
          const ctx=canvas.getContext('2d');ctx.fillStyle='red';ctx.fillRect(0,0,320,320);
          ctx.fillStyle='rgb(190,120,93)';ctx.fillRect(219,70,16,140);
          ctx.fillStyle='rgb(26,88,59)';ctx.fillRect(257,70,20,140);
          ctx.fillStyle='blue';ctx.fillRect(25,38,40,50);
          const dt=new DataTransfer();
          dt.items.add(new File([await new Promise(done=>canvas.toBlob(done))],'changed.png',{type:'image/png'}));
          rp('[data-result]').files=dt.files;
          rp('[data-op=fill-repair-import]').click();
        })()""")
        if not A.wait_css(cdp, '[data-zoom]'):
            raise AssertionError(cdp.eval("rp('[data-fill-status]').textContent"))
        check('局部对照阻断旧版审核', cdp.eval("""!rp('[data-op=fill-approve]') && !rp('[data-op=fill-inspect]') &&
               rp('.wb-repair').textContent.includes('2000 / 3111') && rp('.wb-repair').textContent.includes('区外 0')"""))
        check('两图放大对齐且能辨认修改', A.wait_css(cdp,'canvas[data-loaded]') and cdp.eval("""(()=>{
            const zoom=rp('[data-zoom]');zoom.value='bounds';zoom.dispatchEvent(new Event('change'));
            const [a,b]=document.querySelectorAll('[data-candidate] canvas');
            const blue=c=>c.getContext('2d').getImageData(74,90,1,1).data[2];
            return a.width===153&&b.width===153&&a.height===183&&b.height===183&&blue(a)===0&&blue(b)===255;
        })()"""))
        check('未核对细节与身份禁止采用', cdp.eval("""(()=>{
            rp('[data-local-check=detail]').click();
            return rp('[data-op=fill-repair-adopt]').disabled;
        })()"""))
        cdp.eval("""rp('[data-local-check=outside]').click();rp('[data-op=fill-repair-adopt]').click()""")
        check('采用后仍待四项审核', A.wait_css(cdp, '[data-criterion]') and cdp.eval("""
              document.querySelectorAll('[data-criterion]').length===4 && !rp('[data-criterion]:checked') &&
              rp('.wb-repair summary').textContent.includes('已采用 1 次') && document.querySelectorAll('[data-img]').length===2"""))

        cdp.eval("""document.querySelector('[data-reason]').value='朝向不一致';
                     document.querySelector('[data-op=fill-reject]').click()""")
        if not A.wait_css(cdp, '[data-history] p'):
            raise AssertionError(cdp.eval("document.querySelector('#wb-note').textContent"))
        check('退回可重做且保留理由', cdp.eval("""!document.querySelector('[data-slot=left]').disabled &&
            document.querySelector('[data-history]').textContent.includes('朝向不一致')"""))
        cdp.eval("document.querySelector('[data-slot=left]').click()")
        upload('green')
        cdp.eval("""document.querySelectorAll('[data-criterion]').forEach(el=>el.click());
                    document.querySelector('[data-op=fill-approve]').click()""")
        if not A.wait_css(cdp, '[data-img="2"]'):
            raise AssertionError(cdp.eval("document.querySelector('#wb-note').textContent"))
        check('通过入选保留留出与采样次数', cdp.eval("""document.querySelectorAll('[data-img]:checked').length===2 &&
              document.querySelector('[data-wb-view]').value==='正面' &&
              document.querySelectorAll('[data-repeat]')[1].value==='3' &&
              document.querySelectorAll('[data-wb-view]')[2].disabled"""))
        cdp.eval("""document.querySelector('[data-stage="1"]').click();document.querySelector('[data-op=diagnose]').click()""")
        check('通过图参与重新诊断', A.wait_css(cdp, '[data-diag-count]') and
              cdp.eval("document.querySelector('[data-diag-count]').textContent.includes('2 个来源 · 2 张')"))
        cdp.eval("""const resetSlot=document.querySelector('[data-wb-view]');resetSlot.value='';
                  resetSlot.dispatchEvent(new Event('input',{bubbles:true}))""")
        check('修改留出清除旧报告', cdp.eval("!document.querySelector('[data-diag-count]')"))
        check('取消留出后可重新勾选', cdp.eval("!document.querySelector('[data-img]').disabled"))
        cdp.eval("document.querySelector('.wb-audit').open=true;document.querySelector('[data-op=vision]').click()")
        for _ in range(45):
            if cdp.eval("document.querySelector('#wb-note').textContent.includes('未找到可用模型')"):
                break
            time.sleep(.1)
        check('本机模型缺失给出操作提示', cdp.eval("document.querySelector('#wb-note').textContent.includes('未找到可用模型')"))
        cdp.eval("""document.querySelector('[data-stage="3"]').click()""")
        check('侧身道具不符禁止发布', cdp.eval(f"""(()=>{{
          const card=document.querySelector('[data-op=audit][data-id="{blocked}"]').closest('article');
          return card.textContent.includes('道具 · 不符') && !card.querySelector('[data-op=release]') &&
                 card.querySelectorAll('figure').length===9;
        }})()"""))
        check('合格试验版可人工发布', cdp.eval(f"""(()=>{{
          const action=document.querySelector('[data-op=release][data-id="{ready}"]');
          return !!action && !action.disabled && action.closest('article').textContent.includes('自动审核通过');
        }})()"""))
        check('训练页无脚本异常', not cdp.eval('window.__fvErrors'))
        A.go(cdp, A.BASE + '/#models/5')
        check('存储零数据与分片入口', A.wait_css(cdp, '[data-storage-ready] [data-op=scan]') and
              cdp.eval("document.querySelector('#wb-panel').textContent.includes('0 项可隔离')"))
        check('存储页无脚本异常', not cdp.eval('window.__fvErrors'))
    finally:
        if chrome:
            H.stop(chrome)
        H.stop(proc)
    print(f'{sum(results)}/{len(results)} 通过')
    return int(not all(results))


MUTATIONS = [('total<2 || total>100', 'total<1 || total>100', '单图禁止检查'),
             ('ok && c.eligible && p.tier', 'ok && p.tier', '侧身道具不符禁止发布'),
             ("holdout?1:Number(card.querySelector('[data-repeat]').value)", '1', '诊断不计留出且使用每轮次数'),
             ("actions('approve','通过并选入','disabled')", "actions('approve','通过并选入')", '未核对四项禁止选入'),
             ("file.value='';", "file.dataset.stale='1';", '换方向后清除旧深度图'),
             ('|| !!missing.length', '|| false', '缺少 Face 权重时拦截该模式'),
             ('!ready||!Array.from(checks).every(c=>c.checked)', '!ready', '未核对细节与身份禁止采用'),
             ('el.disabled=!!mode.value||!!foreground(card);', 'el.disabled=mode.value!=="corners"&&(!!mode.value||!!foreground(card));', '旧透视选区变更后阻止生成与导入'),
             ('(r.layers.sleeves||0)', '0', '分层预览分别报告手指与袖口像素'),
             ('run.disabled=!!pending||!size||(!mode.value&&(!marks.size||!!start));', 'run.disabled=false;', '短片跟踪只提供可用部件且未选视频禁止执行'),
             ("if(guard&&sheath)mode.add", "if(false)mode.add", "无标记也能发起自动跟踪，默认拔剑"),
             ("raster.sha256.slice(0,12)", "''", "回执显示逐帧解码摘要"),
             ("sample_views:!!auto&&get('sample').checked", "sample_views:false", "按动作绑定已登记视角和试配选项 draw"),
             ("origin==='original'","origin!=='illustrated' && false","六视角按来源展示，初次导入待复核"),
             ("'重新找回':reasons[j.reason]", "'暂缓贴合':reasons[j.reason]",'返回区间标明重新找回'),
             ("reversal:'左右手不符'", "reversal:'无异常'", "手型冲突明确计数")]

if __name__ == '__main__':
    raise SystemExit(main())
