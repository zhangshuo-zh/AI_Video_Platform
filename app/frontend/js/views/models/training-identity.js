import { escapeHtml as esc } from '../../util.js';

const modes={light:'Plus · 头部与可选腰部各 0.25',soft:'Plus · 头部轻量 0.25',portrait:'Plus · 限定头部 0.65',face:'Plus Face · 限定头部 0.65'};

export function identityPanel(control, choices) {
  if(!control) return '';
  const {files,adapters}=control;
  const missing=role=>files[role].present?'':files[role].name;
  return `<div class="wb-identity" data-vision="${esc(missing('vision'))}"
      data-portrait="${esc(missing('portrait'))}" data-face="${esc(missing('face'))}">
    <label>身份参考<select id="wb-identity">
      <option value="">关闭 · 主参考图生图</option>
      ${Object.entries(modes).map(([key,name])=>`<option value="${key}">${name}</option>`).join('')}
    </select></label>
    <div id="wb-identity-options" hidden>
      <p>主参考只供审核对照。用头部参考约束外观，姿态由骨架或深度图控制。建议选择能看清脸、发色和发冠的独立训练图。</p>
      <div class="wb-fields">
        <label>头部参考<select id="wb-portrait"><option value="">请选择训练图</option>${choices()}</select></label>
        <label>腰部与佩剑<select id="wb-detail"><option value="">不加腰部参考</option>${choices()}</select></label>
        <label>角色 LoRA<select id="wb-adapter"><option value="">不加载 LoRA</option>
          ${adapters.map(a=>`<option data-base="${esc(a.base)}" value="${a.id}${a.step?':'+a.step:''}">#${a.id} · ${esc(a.name)}</option>`).join('')}
        </select></label>
      </div>
      <p id="wb-adapter-note"></p>
      <p>仅支持 3∶4 全身侧身，需在本机 ComfyUI 启用 ComfyUI_IPAdapter_plus。若出现偏色或噪点，先关闭腰部参考，试用头部轻量。核对年龄、发色、发冠和剑鞘，不确定时退回。</p>
      <p id="wb-ip-warning" role="status" hidden></p>
    </div>
  </div>`;
}

export function syncIdentity(host,target) {
  if(!target.matches('#wb-pose,.wb-identity select,[name=base]')) return;
  const $=s=>host.querySelector(s);
  const panel=$('.wb-identity');
  if(!panel) return;
  const active=$('#wb-pose').value!=='none';
  const mode=active?$('#wb-identity').value:'';
  $('#wb-default-guide').hidden=!!mode;
  $('#wb-identity-options').hidden=!mode;
  const detail=$('#wb-detail');
  for(const option of detail.options) option.disabled=!!option.value && option.value===$('#wb-portrait').value;
  if(detail.selectedOptions[0]?.disabled) detail.value='';
  const adapter=$('#wb-adapter');
  for(const option of adapter.querySelectorAll('[data-base]')){
    option.hidden=option.disabled=option.dataset.base!==$('[name=base]').value;
  }
  if(adapter.selectedOptions[0]?.disabled) adapter.value='';
  adapter.disabled=!adapter.querySelector('[data-base]:not(:disabled)');
  $('#wb-adapter-note').textContent=adapter.disabled?'当前角色和底模没有可用的正式 LoRA，可单用身份参考。':'仅列出当前项目、角色和底模的正式版。';
  const {vision,portrait,face}=panel.dataset;
  const missing=mode?[vision,mode==='face'?face:portrait,detail.value&&portrait].filter(Boolean):[];
  const warning=$('#wb-ip-warning');
  warning.classList.toggle('wb-warning',!!missing.length);
  warning.hidden=!missing.length;
  warning.textContent=missing.length?'本机缺少 '+[...new Set(missing)].join('、')+'。安装后请重新诊断，或关闭身份参考。':'';
  $('[data-op=fill-queue]').disabled=active && (!!$('#wb-pose-help > .wb-warning') || !!missing.length);
}

export function readIdentity(host) {
  const value=id=>host.querySelector('#wb-'+id)?.value;
  const mode=value('identity');
  if(!mode) return null;
  if(!value('portrait')) throw Error('请选择一张独立的头部训练图');
  const [job,step]=value('adapter').split(':').map(Number);
  return {mode,portrait:value('portrait'),detail:value('detail')||null,lora_job_id:job||null,...(step?{lora_step:step}:{})};
}

export function identityConfirmation(choice) {
  if(!choice) return '';
  const adapter=choice.lora_job_id?`正式 LoRA #${choice.lora_job_id}${choice.lora_step?' · '+choice.lora_step+' 步':''}`:'不加载 LoRA';
  return `身份参考使用${esc(modes[choice.mode])}${choice.detail?(choice.mode==='light'?'，另加腰部 0.25':'，另加腰部 0.60'):''}，${adapter}。主参考只供审核对照。`;
}

export function identitySummary(item) {
  const identity=item.identity;
  if(!identity) return '';
  return `<p>${esc(modes[identity.mode]||identity.mode)}${identity.detail?' + 腰部参考':''} · ${esc(identity.adapter||'未加载 LoRA')}。核对面部年龄、发色、发冠与可见的剑柄和剑鞘。</p>`;
}
