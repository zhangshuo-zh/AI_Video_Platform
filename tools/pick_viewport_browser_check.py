"""在临时静态页面检验选择器。原生项验证焦点、事件和选值，不假设能读取系统菜单。"""
import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

import _harness as H
import proto_cdp_check as cdp

VIEWS = ((390, 844), (834, 1194), (844, 390), (1194, 834), (320, 568))
# 只改变浏览器向页面报告的可见范围。列表的定位、滚动、焦点与选择均由实际应用处理。
PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:,"><link rel="stylesheet" href="/css/app.css">
<body style="min-height:200vh;overflow:auto"><main style="position:absolute;left:50px;top:205px">
<label for="model">模型</label><select id="model" class="ctl" style="width:200px;height:42px"></select>
</main><script type=module>
import {applyPicks} from '/js/pick.js';
document.documentElement.dataset.theme=location.hash.slice(1);
window.s=document.querySelector('select');
for(let i=0;i<25;i++)s.add(new Option('模型检查点 #'+i,''+i));
s.value='17';
window.seq=[];
s.onchange=e=>seq.push([s.value,e.isTrusted]);
applyPicks();
window.btn=document.querySelector('.fv-pick-btn')||s;
window.list=document.querySelector('.fv-pick-list');
window.trusted=[];
document.addEventListener('click',e=>trusted.push(e.isTrusted));
window.frame=()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))));
window.vv=(t,b,l=0,r=innerWidth,kind='resize')=>{
 for(const [k,v] of Object.entries({offsetTop:t,offsetLeft:l,height:b-t,width:r-l})){
   Object.defineProperty(visualViewport,k,{configurable:true,value:v});
 }
 visualViewport.dispatchEvent(new Event(kind));
 return frame();
};
window.loaded=true;
</script></body></html>"""

MUTATIONS = {
    '按钮与菜单间距': ('const above = r.top - area.top - gutter', 'const above = r.top - gutter'),
    '当前项可见': ('if (follow) revealOption(list, option, opening);', ''),
    '视口平移': ('stopWatching: watchVisualArea(area => placeList(area))', 'stopWatching: () => {}'),
    '保留手动滚动': ('if (follow) revealOption(list, option, opening);', 'revealOption(list, option, opening);'),
    '方向抖动': ('Math.abs(above - below) >= row', 'true'),
    '打开时居中': ('if (center && item.height <= list.clientHeight)', 'if (false)'),
}


def key(c, name, code):
    for action in ('keyDown', 'keyUp'):
        c.cmd('Input.dispatchKeyEvent', type=action, key=name, code=name, windowsVirtualKeyCode=code)
    c.eval('frame()')


def tap(c, expr):
    xy = c.eval("""(el=>{
        const r=el.getBoundingClientRect(), x=r.left+r.width/2, y=r.top+r.height/2;
        return el.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
    })(""" + expr + ")")
    assert xy, ('触点偏移', expr)
    clicks = c.eval('trusted.length')
    c.cmd('Input.dispatchTouchEvent', type='touchStart', touchPoints=[xy])
    c.cmd('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
    c.eval('frame()')
    assert c.eval('trusted') == [True] * (clicks + 1), ('触点未命中', expr)


def bounds(c, name, current=True):
    state = c.eval("""(()=>{
        const v=visualViewport, r=btn.getBoundingClientRect(), m=list.getBoundingClientRect();
        const row=document.getElementById(btn.getAttribute('aria-activedescendant'));
        const item=row?.getBoundingClientRect();
        return {menu:[m.top,m.bottom,m.left,m.right],open:btn.ariaExpanded==='true'&&!list.hidden,
          within:m.top>=v.offsetTop+7&&m.bottom<=v.offsetTop+v.height-7&&m.height>=40
            &&m.left>=v.offsetLeft+7&&m.right<=v.offsetLeft+v.width-7&&m.width>80,
          gap:m.bottom<=r.top-3||m.top>=r.bottom+3, up:m.bottom<=r.top,
          scroll:list.scrollTop, page:scrollY,
          visible:!!item&&item.top>=m.top&&item.bottom<=m.bottom&&
            row.contains(document.elementFromPoint(item.x+item.width/2,item.y+item.height/2))};
    })()""")
    assert state['open'] and state['within'] and state['page'] == 0, (name, state)
    assert state['gap'], ('按钮与菜单间距', state)
    if current:
        assert state['visible'], ('当前项可见', state)
    return state


def check(c, base, w, h, theme):
    suffix = f'?{w}-{theme}'
    c.cmd('Emulation.setDeviceMetricsOverride', width=w, height=h, deviceScaleFactor=1, mobile=True)
    c.cmd('Page.navigate', url=base + suffix + '#' + theme)
    for _ in range(100):
        if c.eval(f"window.loaded===true && location.search==='{suffix}' && location.origin+'/'==='{base}'"):
            break
        time.sleep(.05)
    else:
        raise AssertionError('夹具加载')
    assert c.eval('[innerWidth,innerHeight]') == [w, h]
    if theme == 'day':
        assert c.eval("btn===s && !list && !s.hasAttribute('data-fv-pick')")
        c.eval("s.focus();vv(90,355)")
        key(c, 'Escape', 27)
        assert c.eval("document.activeElement===s && !seq.length && s.value==='17' && !scrollY")
        c.eval('vv(0,innerHeight)')
        key(c, 'ArrowDown', 40)
        assert c.eval("document.activeElement===s && s.value==='18' && !scrollY && !list")
        assert c.eval('seq') == [['18', True]]
        return {'native': True, 'trustedChanges': 1}

    c.eval('vv(90,355)')
    tap(c, 'btn')
    initial = bounds(c, '可见区约束')
    assert c.eval("document.getElementById(btn.getAttribute('aria-activedescendant')).dataset.i==='17'")
    center = c.eval("""(()=>{
        const mid=el=>{const r=el.getBoundingClientRect();return (r.top+r.bottom)/2};
        return Math.abs(mid(list.querySelector('.hi'))-mid(list));
    })()""")
    assert center <= 1, ('打开时居中', center)
    c.eval("vv(100,365,72,300,'scroll')")
    shifted = bounds(c, '视口平移')
    assert shifted['up'] == initial['up'], ('方向抖动', shifted)
    # 上下各约两行空间，连续微幅变高变矮，菜单不应在按钮两侧反复跳动。
    for delta in (-3, 3, -3):
        c.eval(f"vv(btn.getBoundingClientRect().top-105,btn.getBoundingClientRect().bottom+105+({delta}))")
        small = bounds(c, '地址栏变化')
        assert small['up'] == initial['up'], ('方向抖动', small)
    c.eval('list.scrollTop=0;frame()')
    c.eval('vv(80,354)')
    moved = bounds(c, '工具栏展开', current=False)
    assert moved['scroll'] == 0, ('保留手动滚动', moved)
    key(c, 'End', 35)
    bounds(c, '键盘浏览')
    key(c, 'Escape', 27)
    assert c.eval("list.hidden && s.value==='17' && !seq.length && !scrollY")
    tap(c, 'btn')
    c.eval("window.dispatchEvent(new Event('resize'));vv(0,innerHeight)")
    bounds(c, '键盘收起')
    key(c, 'ArrowDown', 40)
    bounds(c, '下一项')
    tap(c, "list.querySelector('[data-i=\"18\"]')")
    assert c.eval("list.hidden && s.value==='18' && document.activeElement===btn && !scrollY")
    assert c.eval("seq") == [['18', False]]  # 自绘按钮转发 change，由源 select 进入业务逻辑
    tap(c, 'btn')
    # 撤销夹具输入，另外跑一次浏览器自己报告的缩放尺寸。
    c.eval("for(const key of ['width','height','offsetTop','offsetLeft']) delete visualViewport[key]")
    c.cmd('Emulation.setPageScaleFactor', pageScaleFactor=1.25)
    c.eval('frame()')
    assert c.eval("Math.abs(visualViewport.scale-1.25)<.01 && visualViewport.width<innerWidth")
    zoom = bounds(c, '实际页面缩放')
    c.cmd('Emulation.setPageScaleFactor', pageScaleFactor=1)
    c.eval('frame()')
    bounds(c, '缩放还原')
    c.cmd('Emulation.setDeviceMetricsOverride', width=w, height=h-46, deviceScaleFactor=1, mobile=True)
    c.eval('frame()')
    assert c.eval('innerHeight') == h - 46
    bounds(c, '高度变化')
    c.eval('scrollBy(0,40);frame()')
    assert c.eval("list.hidden && scrollY===40 && s.value==='18' && seq.length===1")
    return {'open': initial, 'shift': shifted, 'zoom': zoom, 'centerDelta': center, 'clicks': c.eval('trusted.length')}


def execute(c, source, mutation):
    with tempfile.TemporaryDirectory(prefix='fv-pick-') as tmp:
        root = Path(tmp)
        paths = ['js/pick.js', 'js/util.js', 'css/app.css']
        if (source / 'js/ui/visual-area.js').exists():  # 保留使用旧版前端副本复现的能力
            paths.append('js/ui/visual-area.js')
        for path in paths:
            target = root / path
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source / path, target)
        (root / 'index.html').write_text(PAGE, encoding='utf-8')
        if mutation:
            file = root / 'js/pick.js'
            text = file.read_text(encoding='utf-8')
            old, new = MUTATIONS[mutation]
            assert text.count(old) == 1 and old != new
            file.write_text(text.replace(old, new), encoding='utf-8')
            assert file.read_text(encoding='utf-8') == text.replace(old, new)
        httpd, port = H.serve_static(root)
        try:
            base = f'http://127.0.0.1:{port}/'
            if mutation:
                try:
                    check(c, base, *VIEWS[0], 'night')
                except AssertionError as exc:
                    if not exc.args or not isinstance(exc.args[0], tuple) or exc.args[0][0] != mutation:
                        raise
                    print('精确拦截', mutation, flush=True)
                    return
                raise AssertionError('未拦截 ' + mutation)
            return {f'{w}-{theme}': check(c, base, w, h, theme)
                    for w, h in VIEWS for theme in ('day', 'night')}
        finally:
            httpd.shutdown()
            httpd.server_close()


def main():
    if not __debug__:
        raise SystemExit('不可禁用断言')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frontend', type=Path, default=H.FRONTEND)
    parser.add_argument('--mutations', action='store_true')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    p, c = cdp.launch_browser()
    try:
        c.cmd('Page.enable')
        c.cmd('Runtime.enable')
        c.cmd('Emulation.setTouchEmulationEnabled', enabled=True, maxTouchPoints=1)
        if args.mutations:
            for mutation in MUTATIONS:
                execute(c, args.frontend, mutation)
        rows = execute(c, args.frontend, None)
        assert len(rows) == len(VIEWS) * 2
        print('通过', len(rows), c.cmd('Browser.getVersion')['product'])
        if args.out:
            args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        c.s.close()
        H.stop(p)


if __name__ == '__main__':
    main()
