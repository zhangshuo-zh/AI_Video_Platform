/** D1 只读工作区。由现有路由装配，不注册新导航，不在这里提交或签字。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { splitter, mountPanels } from '../ui/split-pane.js';
import { stageHtml, mountStage, frameUrl, takePlayer } from '../ui/media-stage.js';
import { boardHtml, indexShots, mountBoard, thumbnail } from './board.js';
import { canUseDesktop } from './session.js';
import { fileMenu, preparePreview, readReview, reviewHistory, sameFile, videoVersions } from './versions.js';

function shell(id, title, body, actions = '') {
  return `<section class="view on ws" data-workspace="${id}">
    <div class="ws-head">
      ${id === 'writing' ? '' : '<button type="button" data-board>← 分镜墙</button>'}
      <svg class="ws-icon" aria-hidden="true"><use href="#ic-${id === 'writing' ? 'sub-grid' : id === 'review' ? 'sub-film' : 'sub-storyboard'}"/></svg>
      <h1 tabindex="-1" title="${esc(title)}">${esc(title)}</h1>
      <span class="ws-hint">只读试点</span><span class="ws-grow"></span>
      ${actions}
      <button type="button" data-queue aria-controls="right-dock" aria-expanded="false"><svg aria-hidden="true"><use href="#ic-sub-queue"/></svg>队列</button>
      <button type="button" data-exit>退出试用</button>
    </div>${body}</section>`;
}

function strip(rows, id, vertical) {
  return rows.map(row => `<button type="button" data-shot="${row.id}" title="${esc(row.summary)}"
    aria-label="第 ${row.seq} 镜 · ${esc(row.summary || '未填摘要')}"
    ${row.id === id ? 'aria-current="step"' : ''}>
    <span class="ws-thumb">${thumbnail(row)}</span>
    <span><b>${String(row.seq).padStart(2, '0')}</b>${vertical ? '<span>　' + esc(row.summary || '未填摘要') + '</span>' : ''}</span>
  </button>`).join('');
}

function stagePage(entry, rows, shot, review, versions, choice) {
  const s = shot.setting;
  const photoPath = frameUrl(s.first_frame_image) ? s.first_frame_image : s.last_frame_image;
  const ref = frameUrl(photoPath);
  const subtitle = `第 ${s.seq} 镜 · ${s.summary || '未填写画面'}`;
  const mode = review ? '放映室' : '镜头工作台';
  const media = choice ? stageHtml(choice, ref, subtitle)
    : `<div class="ws-empty">${entry.choice ? '原版本已失效，请在检查器里重新选件。'
      : versions.length ? '请在检查器选择要核对的文件。' : '还没有可播放的视频。'}</div>`;
  const notes = `<h2>镜头设定</h2><p class="ws-copy">${esc(s.prompt || s.summary || '暂无描述')}</p>
    <dl>${[['景别', s.shot_size], ['运镜', s.camera_move], ['画幅', s.aspect],
      ['设定时长', s.duration + ' 秒']].map(([label, value]) =>
        `<div><dt>${label}</dt><dd>${esc(value || '未设置')}</dd></div>`).join('')}</dl>`;
  const photo = ref ? `<figure><img src="${frameUrl(photoPath, true)}" alt="分镜参考帧"><figcaption>分镜参考 · ${photoPath === s.first_frame_image ? '首帧' : '尾帧'}</figcaption></figure>` : '';
  const label = choice ? `作业 #${choice.jobId} · 第 ${choice.index + 1} 件　<code>${esc(choice.version)}</code>` : '未选中产物';
  const canReview = store.can('review:read') && store.can('job:read');
  return shell(entry.id, mode + '　' + subtitle, `
    <div class="ws-layout" ${review ? 'data-hide-left' : ''}>
      ${review ? '' : `<aside class="ws-left"><h2><span>本集</span>镜头 <small>${rows.length}</small></h2>
        <nav class="ws-rail" aria-label="本集镜头">${strip(rows, entry.shot, true)}</nav></aside>${splitter('left')}`}
      <div class="ws-center">
        ${review ? '' : `<div class="ws-source">${label}</div>`}
        ${media}
        ${review ? `<nav class="ws-film" aria-label="切换至其他镜头工作台">${strip(rows, entry.shot, false)}</nav>` : ''}
      </div>
      ${splitter('right')}
      <aside class="ws-right"><div class="ws-inspect">
        ${review ? reviewHistory(review) : fileMenu(versions, choice)}
        ${notes}${photo}
      </div><div class="ws-foot">
        <button type="button" data-full>${review ? '完整审核页' : '完整工作台'}</button>
        ${review ? '<button type="button" class="ws-primary" data-desk>回到工作台</button>'
          : canReview ? `<button type="button" class="ws-primary" data-review ${choice ? '' : 'disabled'}>进入审核 →</button>` : ''}
      </div></aside>
    </div>`, `
      ${review ? `<div class="ws-source">${label}</div>` : '<button type="button" data-panel-toggle="left"><svg aria-hidden="true"><use href="#ic-sub-storyboard"/></svg>镜头</button>'}
      <button type="button" data-panel-toggle="right"><svg aria-hidden="true"><use href="#ic-sub-sliders"/></svg>检查器</button>
      <button type="button" data-restore-panels>复位</button>`);
}

export function desktopView(entry, navigate, handoff) {
  let rows, versions, choice, snapshot, player, pendingPreview;
  const current = () => canUseDesktop(store) && store.currentId === entry.project
    && store.currentEpisodeId === entry.episode && store.user.id === entry.user;
  const scoped = { project: entry.project, episode: entry.episode };
  return {
    async render({ signal, initialShot }) {
      const review = entry.id === 'review';
      try {
        if (entry.id === 'writing') {
          rows = await api.shots(entry.episode, { includeJobs: store.can('job:read'), signal });
          return shell(entry.id, '分镜墙', boardHtml(rows, entry.board));
        }
        // 从当前工作台直接进入放映室时只复用眼前的镜头设定，签字、版本和文件必须重读。
        // 后退、重试、重新开页不携带快照，走完整读取。
        if (!review && !initialShot && !entry.choice && current() && store.can('job:read')) {
          pendingPreview = preparePreview(entry.board.previews?.get(entry.shot), signal);
        }
        const shotInfo = review && handoff ? handoff : initialShot;
        const [shot, record] = await Promise.all([
          shotInfo?.shot_id === entry.shot ? shotInfo : api.shotWorkbench(entry.shot, entry.choice?.jobId, { signal }),
          review ? readReview(entry, signal) : null,
        ]);
        if (signal.aborted) return '';
        if (!current() || shot.project_id !== entry.project || shot.episode_id !== entry.episode || shot.shot_id !== entry.shot) {
          throw new Error('项目、集或镜头发生变化，请回分镜脚本重新选择。');
        }
        rows = (shot.shot_index || []).map(row => ({
          ...row, first_frame_image: entry.board.frames?.get(row.id),
        }));
        if (review) {
          choice = entry.choice; // readReview 已匹配本镜、本版本及确切文件。
        } else {
          const { project_id, episode_id, shot_id, setting, shot_index } = shot;
          snapshot = { project_id, episode_id, shot_id, setting, shot_index };
          versions = store.can('job:read') ? videoVersions(shot) : [];
          choice = entry.choice
            ? versions.some(v => sameFile(v, entry.choice)) ? entry.choice : null
            : versions.find(v => v.formal) || versions.find(v => v.preferred);
        }
        return stagePage(entry, rows, shot, record, versions, choice);
      } catch (error) {
        choice = null;
        if (signal.aborted) return '';
        return shell(entry.id, '暂时无法打开', `<div class="ws-empty" role="alert">
          <p>${esc(error.message)}</p><button type="button" data-retry>重新读取</button>
          ${review ? '<button type="button" data-desk>回到工作台</button>' : ''}</div>`);
      }
    },

    prepareSwap(root) {
      if (choice && current()) player = takePlayer(root, entry.board, choice);
      if (pendingPreview) {
        const prepared = pendingPreview(player || !current() ? null : choice);
        player ||= prepared;
        pendingPreview = null;
      }
    },

    mount(root, signal) {
      const host = root.querySelector('[data-workspace]');
      if (!host) return;
      const board = entry.board;
      const search = document.getElementById('ws-palette');
      if (search) search.hidden = false;
      signal.addEventListener('abort', () => {
        if (search) search.hidden = true;
        host.querySelector('[data-queue]')?.dispatchEvent(new Event('workspace:leave', { bubbles: true }));
      }, { once: true });
      const to = (id, shot = null, file = null) => {
        const desktop = { ...entry, id, shot, choice: file, key: undefined };
        const sub = id === 'writing' ? 2 : id === 'review' ? 1 : undefined;
        const param = id === 'review' ? file.jobId : shot || undefined;
        return navigate(id, { ...scoped, sub, param, desktop, desktopSnapshot: id === 'review' ? snapshot : undefined });
      };
      if (host.querySelector('.ws-board')) {
        indexShots(board, rows);
        mountBoard(host, rows, board, signal);
      }
      if (host.querySelector('.ws-layout')) {
        if (choice) {
          entry.choice = choice;
          board.files.set(entry.shot, choice);
        }
        board.selected = entry.shot;
        board.focus = true;
        mountPanels(host, entry.user, signal);
        mountStage(host, choice, signal, board, player);
        player = null;
        const item = host.querySelector('[aria-current="step"]');
        if (item) {
          const rail = item.parentElement;
          rail.scrollTop = item.offsetTop - rail.clientHeight / 2;
          rail.scrollLeft = item.offsetLeft - rail.clientWidth / 2;
        }
        host.querySelector('h1').focus({ preventScroll: true });
      }
      host.addEventListener('error', e => {
        if (e.target.matches?.('.ws-thumb img,figure img')) e.target.hidden = true;
      }, { capture: true, signal });
      host.addEventListener('click', e => {
        const button = e.target.closest('button');
        if (!button || signal.aborted || !current()) return;
        const data = button.dataset;
        if ('exit' in data) return navigate('writing', { ...scoped, sub: 2, param: undefined, exitDesktop: true });
        if ('retry' in data) return navigate(entry.id, { ...scoped, desktop: entry });
        if ('board' in data) return to('writing');
        if (data.shot && Number(data.shot) !== entry.shot) {
          const shot = Number(data.shot);
          return to('shot', shot, board.files.get(shot) || null);
        }
        if ('desk' in data) return to('shot', entry.shot, entry.choice);
        if ('version' in data) {
          const file = versions[Number(data.version)];
          if (file && !sameFile(choice, file)) return to('shot', entry.shot, file);
        }
        if ('review' in data && choice && store.can('review:read')) return to('review', entry.shot, choice);
        if ('full' in data) {
          if (entry.id === 'review') return navigate('review', { ...scoped, sub: 1, param: choice.jobId,
            reviewReturn: { artifactChoice: choice, projectId: entry.project, fromDesktop: true, episode: entry.episode, shot: entry.shot } });
          return navigate('shot', { ...scoped, param: entry.shot, shotEntry: {
            shotId: entry.shot, fromDesktop: true, focus: 'review', jobId: choice?.jobId, artifactChoice: choice,
            reviewPosition: choice && { scope: `shot/${entry.shot}`, version: choice.jobId, time: choice.time },
          } });
        }
      }, { signal });
    },
  };
}
