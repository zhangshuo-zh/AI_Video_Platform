// 直接从项目加载零构建模块。仅内存样例，不打开数据库，不访问接口。
import assert from 'node:assert/strict';

// store 依赖的编辑会话在模块初始化时绑定 beforeunload。仅为 Node 提供事件目标。
globalThis.window = new EventTarget();
const { store } = await import('../app/frontend/js/store.js');
const { rememberReel, shotReel } = await import('../app/frontend/js/shot-reel.js');
const { checklistHtml } = await import('../app/frontend/js/views/review-checklist.js');

const shots = Array.from({ length: 55 }, (_, i) => ({ id: 300 + i, seq: 1 + i, summary: '镜头' + i }));
const entries = shots.map(({ seq }) => ({ seq, result: { job_id: 10 + seq, capability: 'video' },
  preview: { thumbnail: 'data:image/jpeg;base64,AAAA', duration: 1.5 } }));
const d = { shot_id: 300, project_id: 2, episode_id: 9, videos: { jobs: [{job_id: 11, status:'succeeded'}] } };
const session = { id: 27 };
const setup = (source = entries) => {
  Object.assign(store,{ user:session, permissions:['job:read'],currentId:2,currentEpisodeId:9,contextGeneration:1 });
  rememberReel(2,9,shots,source);
};
const get = (data=d, job=11, signal=new AbortController().signal) => shotReel(data,signal,job);
setup();
const read=get();
assert.equal(read(shots[0]).job,11);
assert.equal(shots.filter(read).length,48);
assert.equal(read({...shots[0],summary:'已换描述'}), undefined);
assert.equal(read({...shots[0],seq:3}),undefined);
setup([{...entries[0],result:null},{...entries[1],preview:{thumbnail:'blob:unexpected'}},
  {...entries[2],preview:{thumbnail:'data:image/jpeg;base64,'+'A'.repeat(1024*1024)}}]);
assert.equal(shots.filter(get()).length,0);
console.log('通过 · 无回执、其他来源、重排、内容变化、48 张及总字符上限');
for (const changed of [{user:{id:27}},{permissions:[]},{contextGeneration:2},{user:null}]) {
  setup();
  Object.assign(store,changed);
  assert.equal(get(),undefined);
}
for (const changed of [{project_id:5},{episode_id:3},{videos:{...d.videos,source_stale:true}}]) {
  setup();
  assert.equal(get({...d,...changed}),undefined);
}
setup();
assert.equal(get(d,12)(shots[0]),undefined);
setup();
assert.equal(get({...d,videos:{jobs:[]}})(shots[0]),undefined);
setup();
const controller = new AbortController();
globalThis.document = { querySelector() {return null;} };
get(d,11,controller.signal);
controller.abort();
await Promise.resolve();
assert.equal(get(),undefined);
console.log('通过 · 会话对象变化、权限撤销、切换、过期、作业不符、作业移除和离开释放');
const html = checklistHtml({
  auto: ['pass','warn','block','unexpected'].map(level=>({level,label:'tag-'+level})),
  human: [{label:'<风险项>',code:'human.check',state:'issue',required:true,state_label:'不合格',question:'请逐帧看'}],
  counts:{auto_total:4,auto_blocking:1,auto_warning:1}, can_approve:false,decision_label:'不能通过'
},{compact:true});
assert.ok(html.includes('<details open>'));
const [main,passed]=html.split('<details class="sd-passed">');
for (const label of ['tag-warn','tag-block','tag-unexpected','待核实']) assert.ok(main.includes(label));
assert.ok(!main.includes('tag-pass') && passed.includes('tag-pass'));
assert.ok(html.includes('不能通过') && html.includes('请逐帧看') && !html.includes('<风险项>'));
assert.equal((html.match(/data-check="human.check"/g)||[]).length,3);
assert.ok(html.includes('data-state="issue" aria-pressed="true"'));
console.log('通过 · 提醒、阻塞、未知等级、人工必看、未授权通过、转义和辅助状态');

for (const required of [false, true]) {
  const cl = {
    human:[{label:'台词能对上', code:'content.dialogue_sync', required, state_label:'未看'}],
    counts:{human_required:required ? 5 : 4, human_done:0},
  };
  for (const options of [{}, {compact:true, review:true}, {compact:true, meter:true}]) {
    const markup = checklistHtml(cl, options);
    assert.ok(markup.includes(required ? '必看 0/5' : '必看 0/4'));
    assert.ok(markup.includes(`class="sd-requirement">${required ? '必看' : '选查'}</span>`));
    assert.match(markup, /class="chip sd-state amber">未看<\/span>/);
  }
}
console.log('通过 · 同一台词项跟随服务端切换必看与选查，三种视图分母一致');
