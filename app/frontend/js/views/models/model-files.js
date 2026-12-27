/** 把登记、引擎部署和验证分开。离线工具只拼装命令，不读取文件或联系下载源。 */
import { api } from '../../api.js';
import { gotoEntry } from '../../goto.js';
import { escapeHtml as esc } from '../../util.js';
import { openModelTarget } from '../../workspace/model-links.js';
import { modelName, routeKey, serviceModel } from '../../workspace/model-selection.js';
import { cache, licenseTypeLabel, sourceLabel } from './shared.js';
import { showInstances } from './instances.js';

function group(row) {
  if (row.status==='registration_only') return 'orphan';
  if (!row.model_code) return 'unknown';
  if (row.backend==='cloud' || row.backend==='remote') return row.backend;
  return serviceModel(row) ? 'service' : row.home_env ? 'local' : 'unknown';
}
const title = {local:'下载与安装', service:'安装与接入', cloud:'云端接入', remote:'自建服务', orphan:'核对登记', unknown:'核对规格'};
export const setupLabel = row => title[group(row)];

const action = (id, label) => `<button type="button" class="btn sm" data-setup-action="${id}">${label}</button>`;
const step = (heading, detail, controls='') =>
  `<li><div><b>${heading}</b><p>${detail}</p>${controls}</div></li>`;

function commandPanel() {
  return `<details class="repo-command">
      <summary>已下载单个文件？生成校验接收命令</summary>
      <p>把文件放在本机的 Downloads 目录。在项目根目录执行下方命令，核对来源提供的 SHA-256 后接收到受管目录。预留约两倍文件空间，完整文件不会覆盖同名文件。</p>
      <label>文件名<input class="ctl" type="text" autocomplete="off" spellcheck="false" data-file-name placeholder="例如 model.safetensors"></label>
      <label>发布方 SHA-256<input class="ctl" type="text" autocomplete="off" autocapitalize="none" spellcheck="false" data-file-sha placeholder="64 位十六进制摘要"></label>
      <p role="status" data-file-note>只填文件名和摘要。请勿粘贴下载链接、密钥或完整路径。</p>
      <div hidden data-file-preview>
        <textarea class="ctl" rows="4" aria-label="接收命令" readonly spellcheck="false" data-file-command></textarea>
        <button type="button" class="btn sm" data-copy-command>复制命令</button>
        <p>命令在终端执行后才会校验。默认接收位置为数据库旁的 model-downloads，可由 FASTVIDEO_DOWNLOAD_DIR 覆盖。核验失败时保留分片。</p>
      </div>
    </details>`;
}

function bindCommand(host) {
  const find = k => host.querySelector(k);
  const name = find('[data-file-name]'), digest = find('[data-file-sha]');
  const preview = find('[data-file-preview]'), command = find('[data-file-command]');
  const note = find('[data-file-note]');
  const check = () => {
    const file = name.value, sha = digest.value.toLowerCase();
    // 和 model_parts.receive 的命名约束一致，命令行另排除选项前缀与一切 shell 元字符。
    const safe = /^[a-zA-Z0-9_][\p{L}\p{N}_.-]{0,160}$/u.test(file) && new TextEncoder().encode(file).length<=255;
    const valid = /^[0-9a-f]{64}$/.test(sha);
    name.setAttribute('aria-invalid',String(!!file && !safe));
    digest.setAttribute('aria-invalid',String(!!sha && !valid));
    preview.hidden = !safe || !valid;
    command.value = preview.hidden ? '' :
      `app/backend/.venv/bin/python tools/receive_model.py '${file}' ${sha} < "$HOME/Downloads/${file}"`;
    note.textContent = !safe ? '文件名须以英文字母、数字或下划线开头，只用文字、数字、点、横线和下划线，最多 161 字符、255 字节。'
      : !valid ? '请填入发布方提供的完整 64 位十六进制 SHA-256。' : '命令已生成，尚未执行。此步骤不会安装或登记模型。';
  };
  name.oninput = digest.oninput = check;
  find('[data-copy-command]').onclick = async () => {
    check();
    const value=command.value;
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      if (command.value===value) note.textContent='命令已复制，执行前请核对文件名和摘要。';
    } catch {
      if (command.isConnected && command.value===value) {
        command.focus();
        command.select();
        note.textContent='浏览器未允许复制，已选中命令，请手动复制。';
      }
    }
  };
}

/** 与 runtime.py 的路径优先级、runners_pkg 的实际模型参数一致，仅供核对。 */
function runtimePlan({provider,model_code:code}) {
  if(provider==='fastmetal' && ['fastmetal-1.3b-qad','fastmetal-5b-qad'].includes(code)) {
    const small=code==='fastmetal-1.3b-qad';
    return {
      extra:small?'FASTVIDEO_FASTMETAL_MODEL':'',
      note:`检查 FastVideo 根目录中的 ${small?'FastMetal-1.3B-QAD（可单独覆盖）':'FastMetal-5B-QAD（不使用 1.3B 的覆盖目录）'}，应包含 mlx_dit.json、mlx_dit.safetensors、text_encoder、tokenizer 和 vae。`,
    };
  }
  if(provider==='mlx-video') return {
    extra:'FASTVIDEO_MLX_VIDEO_MODEL',
    note:'检查 mlx-video 环境和转换后权重目录中的 config.json。当前执行入口需要 I2V 条件图，不能仅凭清单推断支持纯文本生成。',
  };
  if(provider==='mflux' && code==='flux1-schnell') return {
    extra:'FASTVIDEO_MFLUX_BIN',
    note:'优先核对 mflux-generate 可执行文件。执行参数使用 mflux-community/flux-1-schnell-mflux-q4，首次运行可能联网获取权重。',
  };
  if(provider==='voxcpm2' || provider==='ace-step') {
    const tts=provider==='voxcpm2';
    return {
      extra:'FASTVIDEO_MLX_AUDIO_BIN',
      note:`执行入口 mlx_audio.${tts?'tts':'music'}.generate，核对 CLI 是否支持 mlx-community/${tts?'VoxCPM2-8bit':'ACE-Step1.5-MLX-4bit'}。首次运行可能联网获取权重。`,
    };
  }
  return {note:'请按引擎说明核对实际权重加载参数。'};
}

function runtimeLine(items,name) {
  const item=items.find(r=>r.env_name===name);
  if (!item) return name+' · 未返回此项';
  const state=({ok:'已找到',missing:'路径无效'})[item.state] || (item.effective?'未检查':'未设置');
  const path=item.effective || '';
  // 本地路径不应包含 URL 或临时访问参数，不复制误填的凭据。
  const display=/:\/\/|[?#]/.test(path)?'请到参数管理核对本地路径':path;
  return [name,state,item.locked?'环境变量优先':'',display].filter(Boolean).join(' · ');
}

function setupSteps(row, mode) {
  if (mode==='orphan') return step('检查规格是否已移除',
    '当前登记与清单不匹配。核对引擎版本和模型标识，先保留原有权重与历史记录。');
  if (mode==='unknown') return step('核对适配器',
    '清单尚未提供完整安装信息。请先核对模型标识、支持的参数和部署说明。');
  if (mode==='remote') return step('在自建主机准备服务',
    '核对部署机器、服务版本与远程模型 ID。自建登记没有独立默认轨，本机同名权重和验证记录不能代替它。');
  if (mode==='cloud') return step('核对服务商与密钥',
    `此档通过 API 调用，无需本地权重。请在参数管理中核对${row.key_env_hint ? '变量 <code>'+esc(row.key_env_hint)+'</code> 或' : ''}供应商密钥与端点。提交前确认价格和使用范围。`,
    action('settings','管理密钥'));
  if (mode==='service') {
    const details = {
      comfyui:'在运行 ComfyUI 的机器上核对模型目录、工作流节点及其引用的权重文件名。提交前再检查工作流。',
      ollama:'在目标机器安装 Ollama，并从授权来源获取指定版本，用 ollama list 核对本机模型标签。登记不会拉取模型。',
      draw_things:'从授权来源将权重导入 Draw Things，在应用内选中模型。登记时将应用实际显示的文件名填入权重路径。',
    };
    return step('准备引擎和权重',details[row.provider]) +
      step('核对执行实例','确认实际主机、显卡和连接状态。通过隧道连接的本地接口也可能使用云主机。',
        action('instances','管理实例'));
  }
  return step('获取授权权重','从发布方授权渠道获取文件，核对版本、许可、权重精度和校验摘要。多文件模型须保留完整目录结构。',commandPanel()) +
    step('安装到运行环境',`${esc(runtimePlan(row).note)}受管下载目录与登记路径都不会改变引擎加载位置。`,
      `<p class="repo-path" data-setup-path role="status">正在核对运行时目录…</p>${action('settings','运行时路径')}`);
}

function guide(row, mode) {
  const reg = row.registered;
  const status = cache.catalog.status_labels?.[row.status] || row.status;
  const route = cache.providers?.find(s=>s.capability===row.capability && s.backend===row.backend);
  const matches = route && route.provider===row.provider && route.model===row.model_code;
  const routeNote = !route ? '' : !matches ? '当前能力轨未选用此档。'
    : !route.enabled ? '对应能力轨已停用。' : route.is_default ? '当前默认轨使用此档。' : '此档已指定到非默认轨。';
  const known = mode!=='orphan' && mode!=='unknown';
  const attach = row.provider==='comfyui' && !reg ? '可按实例使用工作流，无需单独登记。' :
    !reg ? '登记本机元数据，登记不会安装权重。' : row.enabled ? '登记已启用。' : '登记已停用，请先核对后再启用。';
  return `<header class="ml-line">
      <h2>${title[mode]}</h2><button class="btn sm" type="button" data-setup-action="back">返回对比</button></header>
    <div class="repo-identity">
      <strong>${esc(modelName(row))}</strong>
      <span>${esc(sourceLabel(row.backend))} · ${esc(row.provider)} / ${esc(row.model_code || '未指定')}</span>
      <span>${esc(status)}${reg ? ' · '+esc(licenseTypeLabel(row.license_type)):''}</span>
    </div>
    <ol>${setupSteps(row,mode)}
      ${step('登记与参数',`${known?attach:'先核对规格，仅修改登记不会补齐缺失的适配器。'}${row.params?.length?' 可查看 '+row.params.length+' 项参数及允许范围。':''}`,
        action('detail','查看详情') + action('form',reg?'编辑登记':'登记此档'))}
      ${known ? step('核对验证与路由',`${routeNote}环境检查只检查依赖或连接。能力轨达到生产可用需环境、真实调用和产物验收三项通过。`,
        (route?action('route','配置能力轨'):'') + (reg?action('history','验证记录'):'')) : ''}
    </ol>`;
}

export function mountFiles(root, signal, { lookup, detail, form }) {
  const host = root.querySelector('[data-repo-setup]');
  const desk = root.querySelector('.ml-desk');
  let pending, origin;
  const clear = () => {
    pending?.abort();
    host.hidden=true;
    host.replaceChildren();
    desk.hidden=false;
  };
  const open = async (row, button) => {
    clear();
    origin=button;
    const mode=group(row);
    host.innerHTML=guide(row,mode);
    host.dataset.mode=mode;
    host.dataset.setupKey=routeKey(row);
    desk.hidden=true;
    host.hidden=false;
    host.querySelector('h2').tabIndex=-1;
    host.querySelector('h2').focus({preventScroll:true});
    if (host.getBoundingClientRect().top<0 || host.getBoundingClientRect().top>innerHeight*.4)
      host.scrollIntoView({block:'start'});
    if (mode!=='local') return;
    bindCommand(host);
    pending=new AbortController();
    const own=pending.signal;
    const target=host.querySelector('[data-setup-path]');
    target.textContent=`正在核对 ${row.home_env}…`;
    try {
      const result=await api.runtimePaths({signal:own});
      if (own.aborted || !target.isConnected || signal.aborted) return;
      const names=[row.home_env,runtimePlan(row).extra].filter(Boolean);
      target.textContent=names.map(name=>runtimeLine(result.items,name)).join('\n')
        + (result.worker_needs_restart?'\nWorker 需重启':'');
    } catch {
      if (!own.aborted && target.isConnected) target.textContent='读取目录失败，请重新打开接入说明或到参数管理核对。';
    }
  };
  signal.addEventListener('abort',()=>pending?.abort(),{once:true});
  root.querySelector('.ml-layout').addEventListener('click', e=>{
    if (signal.aborted) return;
    const el=e.target.closest('button');
    if (!el) return;
    if (el.matches('[data-select],[data-compare]')) {
      if(!host.hidden) clear();
      return;
    }
    if (el.hasAttribute('data-model-setup')) {
      const row=lookup(el.closest('[data-model-key],[data-model-target]')?.dataset);
      if (row) void open(row,el);
      return;
    }
    const kind=el.dataset.setupAction;
    if (!kind || host.hidden) return;
    const row=lookup({modelKey:host.dataset.setupKey});
    if (!row) return;
    if (kind==='back') {
      clear();
      if (origin?.isConnected && origin.getClientRects().length) origin.focus();
      else root.querySelector('#repo-search').focus();
    } else if(kind==='instances') gotoEntry({module:'models',sub:1,onEnter:()=>showInstances()});
    else if(kind==='settings') gotoEntry({module:'system-config',sub:2});
    else if(kind==='form') form(row);
    else if(kind==='detail') detail(row);
    else if(kind==='route') openModelTarget({sub:1,capability:row.capability,backend:row.backend});
    else if(kind==='history') openModelTarget({sub:3,capability:row.capability,backend:row.backend,provider:row.provider,model_code:row.model_code});
  },{capture:true,signal});
}
