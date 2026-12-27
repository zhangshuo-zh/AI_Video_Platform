import { api } from '../api.js';
import { ACTIVE_PROJECTS, ORPHAN } from '../job-queue-scope.js';
import { pollWhileVisible } from '../ui/visible-poll.js';

/** 推送提示队列有变化，作业与费用仍由同一轮 REST 刷新提供。
 * 接口只支持按项目或全部可见项目订阅，无主和在产筛选留给队列查询。 */
export function bindQueueLive(badge, signal, canRefresh, refresh) {
  let source;
  let scope;
  let suspended = false;
  const close = () => {
    source?.close();
    source = null;
  };
  signal.addEventListener('abort', close, { once: true });
  // 进入浏览器的前进后退缓存时路由仍挂载，旧页的长连接会挤占同源请求。
  const suspend = () => {
    suspended = true;
    close();
  };
  const resume = () => {
    if (!suspended) return;
    suspended = false;
    connect();
  };
  window.addEventListener('pagehide', suspend, { signal });
  window.addEventListener('pageshow', resume, { signal });
  pollWhileVisible(() => {
    if (canRefresh()) return refresh({ poll: true });
  }, 3000, signal);

  function status(online, label) {
    if (!badge) return;
    badge.classList.toggle('on', online);
    if (badge.textContent.trim() !== label) {
      const dot = document.createElement('span');
      dot.className = 'sse-dot';
      badge.replaceChildren(dot, ' ' + label);
    }
  }

  function connect() {
    if (suspended || scope === undefined || signal.aborted) return;
    status(false, '实时待命');
    const stream = new EventSource(api.eventsStreamUrl(scope === ORPHAN || scope === ACTIVE_PROJECTS ? '' : scope));
    source = stream;
    let last;
    stream.addEventListener('open', () => {
      if (stream === source) status(true, '实时推流已连接');
    });
    stream.addEventListener('error', () => {
      if (stream === source) status(false, '实时推流重连中');
    });
    stream.addEventListener('snapshot', event => {
      if (stream !== source) return;
      let snap;
      try { snap = JSON.parse(event.data); } catch { return; }
      if (!snap || typeof snap !== 'object') return;
      status(true, `实时同步 (${snap.active_jobs ?? 0} 活跃)`);
      const key = JSON.stringify([snap.jobs || [], snap.pipeline_runs || []]);
      if (last !== undefined && key !== last && !document.hidden && canRefresh()) refresh();
      last = key;
    });
  }

  return project => {
    if (signal.aborted || typeof EventSource === 'undefined' || scope === project) return;
    close();
    scope = project;
    connect();
  };
}
