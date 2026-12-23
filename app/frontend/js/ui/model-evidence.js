/** 对照栏只读已经完成的作业。模型名、端点、验证结果不能代替具体一份产物。 */
import { api } from '../api.js';
import { escapeHtml as esc } from '../util.js';
import { unitLabel } from '../enums.js';
import { quoteFor, hourlyFor, jobCost, serviceModel, hostLabel, nodeName, fromJob } from '../workspace/model-selection.js';
import { quoteMoney } from '../model-submission.js';
import { artifactKind, readJobArtifacts } from '../job-artifacts.js';

const seconds = ms => ms>0 ? (ms/1000).toFixed(2)+' 秒' : '用时未知';
const gib = value => (value/2**30).toFixed(1)+' GiB';
const risk = {room:'有余量',tight:'余量紧张',over:'超出登记容量',unknown:'容量待核实'};
const opt = (id, text, active) => `<option value="${id}" ${active?'selected':''}>${esc(text)}</option>`;
const numberBox = (key,label,val,step='any') => `<label>${esc(label)}<input class="ctl" type="number" min="0" step="${step}" data-meter="${key}" value="${esc(String(val))}"></label>`;
export function deviceInfo(slot, host) {
  const {row,node,nodeId,instances,history,sample} = slot;
  const cloud=row.backend==='cloud', comfy=serviceModel(row);
  const service=node || instances.find(n=>n.id===sample?.engine_instance_id);
  const detail=host ? [host.os==='Darwin'?'macOS':host.os, host.arch, host.memory_gib?host.memory_gib+' GiB 整机内存':'内存未知'].join(' · ') : '本机信息未读取';
  const endpoint = n=>`${hostLabel(n)} · ${nodeName(n)}${n.enabled?'':'（停用）'}`;
  const prior=[...new Set(history.map(j=>j.engine_instance_id))].filter(id=>!instances.some(n=>n.id===id));
  const choices = [...instances.map(n=>opt(n.id,endpoint(n),nodeId===n.id)),
    ...prior.map(id=>opt(id||'',id?'历史实例 #'+id+'（已移除）':'未绑定实例的历史记录',id===nodeId))];
  const trace = service?.last_probe_at ? `上次探测 ${esc(service.last_probe_at.slice(0,16))} · ${service.last_probe_state==='ok'?'连接正常':'未通过'}` : '没有探测记录';
  let capacity = cloud?'由云端 API 托管':row.backend==='remote'?'远程自建 · 需核对远端硬件':detail;
  if (comfy) capacity=node ? node.cloud_provider==='local' && !node.vram_gb ? detail : [node.gpu_name || '设备未登记',node.vram_gb? node.vram_gb+' GiB 显存':'显存未知'].join(' · '): '当前没有可用实例';
  else if (instances.length) capacity=service? '上次执行 · '+endpoint(service) : '服务型引擎 · '+instances.filter(i=>i.enabled).length+' 个启用实例';
  return `<div class="ml-device">
    ${comfy && choices.length?`<select class="ctl" data-node aria-label="执行实例">${choices.join('')}</select>`:''}
    <strong>${esc(capacity)}</strong>
    ${service?`<small>${trace}</small>`:''}
    ${sample?.peak_bytes ? `<small data-risk="${sample.memory_risk}">历史峰值 ${gib(sample.peak_bytes)} · ${sample.gpu_changed?'设备已变化':risk[sample.memory_risk]}</small>`:
      cloud?'':'<small>没有峰值记录，需实测配置</small>'}
  </div>`;
}

export function costOptions(slot) {
  const {row, node, sample} = slot;
  if (row.backend==='cloud') {
    const prices=row.prices||[];
    if (!prices.length) return '<small>暂无计价档，提交前需另行核价。</small>';
    return `<label>价目<select class="ctl" data-price>${prices.map((p,i)=>opt(i,[
      p.label, ...Object.entries(p.when||{}).map(([k,v])=>k+'='+v), quoteMoney(p.amount_micros,p.currency)+' / '+unitLabel(p.unit)
    ].filter(Boolean).join(' · '),i===slot.price)).join('')}</select></label>
    <div data-qty></div><output data-cost></output>`;
  }
  if (!node) return '<small>无按量报价。电费和自购硬件成本另计。</small>';
  const rate = node.hourly_price_micros;
  const time = sample?.execution_ms || sample?.elapsed_ms;
  return `<div class="ml-pair">
    ${numberBox('rate',(node.currency || 'CNY')+' / 小时',slot.rate ?? (rate!=null?rate/1e6:''))}
    ${numberBox('seconds','用时（秒）',slot.seconds ?? (time?time/1000:''))}
    </div><output data-cost></output>
    <small>${rate?'登记时价':'手填时价'} · ${sample?.execution_ms?'执行时间':time?'作业耗时参考':'自填用时'}，仅本次试算</small>`;
}

export function bindCost(host,slot) {
  const output=host.querySelector('[data-cost]');
  if (!output) return;
  const price=host.querySelector('[data-price]');
  function calculate() {
    const bill=price ? quoteFor(slot.row.prices[price.value],slot.qty)
      : hourlyFor(slot.rate,slot.seconds,slot.node.currency);
    output.textContent=bill ? '预计 '+bill : (price?'填写有效计价数量':'填写时价和用时');
  }
  function bind(input) {
    const key=input.dataset.meter;
    slot[key]=input.value;
    input.oninput=()=>{slot[key]=input.value;calculate();};
  }
  if (price) {
    const paint=()=>{
      const p=slot.row.prices[price.value];
      host.querySelector('[data-qty]').innerHTML=numberBox('qty','数量 · '+unitLabel(p.unit),slot.qty??p.default_quantity??1);
      bind(host.querySelector('[data-meter]'));
      calculate();
    };
    price.onchange=()=>{slot.price=Number(price.value);slot.qty=null;paint();};
    paint();
  } else {host.querySelectorAll('[data-meter]').forEach(bind);calculate();}
}

export function sampleInfo(slot) {
  const {sample,jobs} = slot;
  if (!sample) return '<small>当前范围还没有成功样本。</small>';
  return `<div class="ml-line"><select class="ctl" data-job aria-label="成功样本">${jobs.map(j=>
      opt(j.id,'#'+j.id+' · '+(j.finished_at?.slice(5,16)||'已完成')+(j.engine_instance_id?' · 实例 '+j.engine_instance_id:''),j.id===sample.id)).join('')}</select>
    <button class="btn sm" type="button" data-view>详情</button></div>
    <span class="ml-amount">${seconds(sample.elapsed_ms)} · ${esc(jobCost(sample))}</span>
    <div data-sample="${sample.id}">读取产物…</div>`;
}

export async function loadSample(panel, slot, pid, signal) {
  const jid=slot.sample?.id;
  const host=panel.querySelector('[data-sample]');
  if (!host || !jid) return null;
  try {
    const [job, result]=await Promise.all([api.job(jid,{signal}),readJobArtifacts(jid,{signal})]);
    if (signal.aborted || !host.isConnected) return null;
    if (job.project_id!==pid || job.id!==jid || fromJob(job)!==slot.key ||
        (job.engine_instance_id??null)!==(slot.sample.engine_instance_id??null) || job.status!=='succeeded')
      throw new Error('作业来源有变化，请刷新');
    const prompt=job.prompt_snapshot || '';
    const kind=({tts:'audio',music:'audio'})[job.capability] || job.capability;
    const items=(result.items||[]).flatMap((f,index)=>f.exists && f.size>0 &&
      (artifactKind(f.path)===kind || kind==='text' && /[.](txt|md)$/i.test(f.path))?[{...f,index}]:[]);
    host.innerHTML=`<div data-output></div>
      ${items.length>1?`<select class="ctl" aria-label="预览文件">${items.map(f=>opt(f.index,f.path.split('/').pop(),false)).join('')}</select>`:''}
      <details><summary>提示词与参数</summary><p></p></details>`;
    const params=Object.entries(job.params||{}).filter(([k])=>['width','height','steps','seed','checkpoint','duration','fps','frames','cfg','temperature','max_tokens','think','thinking'].includes(k));
    host.querySelector('p').textContent=prompt+'\n'+params.map(([k,v])=>k+' '+v).join(' · ');
    const out=host.querySelector('[data-output]');
    let request=0;
    async function show(item) {
      const n=++request;
      if (!item) {out.textContent=result.error?'产物读取失败，请重试':'无可预览文件，可查看作业详情';return;}
      const src=api.jobArtifactUrl(jid,item.index);
      if (kind==='text') {
        out.textContent='读取文本…';
        if (item.size>262144) {out.textContent='长文本请查看作业详情';return;}
        try {
          const res=await fetch(src,{signal});
          if (!res.ok) throw new Error();
          const text=await res.text();
          if (n===request) out.textContent=text;
        } catch { if (n===request) out.textContent='文本已失效，请核对作业'; }
      } else {
        out.innerHTML=kind==='image'?`<a href="${src}" target="_blank" rel="noopener"><img alt="作业 #${jid}" src="${src}"></a>`:
          `<${kind} src="${src}" preload="metadata" playsinline controls></${kind}>`;
        const media=out.querySelector('img,video,audio');
        media.onerror=()=>{if(n===request)out.textContent='预览不可用，请检查作业产物';};
      }
    }
    const picker=host.querySelector('select');
    if (picker) picker.onchange=()=>show(items.find(i=>i.index===Number(picker.value)));
    void show(items[0]);
    return {prompt,params};
  } catch (error) {if (!signal.aborted)host.textContent=error.message;return null;}
}
