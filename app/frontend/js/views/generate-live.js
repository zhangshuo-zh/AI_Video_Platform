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

  let listFailed = false;
  let connection = '列表连接中';
  function status(label = connection) {
    connection = label;
    if (!badge) return;
    const text = listFailed ? '列表读取失败' : label;
    badge.classList.toggle('on', !listFailed && label === '列表实时更新');
    if (badge.textContent !== text) badge.textContent = text;
  }

  function connect() {
    if (suspended || scope === undefined || signal.aborted) return;
    if (typeof EventSource === 'undefined') return status('列表定时刷新');
    status('列表连接中');
    const stream = new EventSource(api.eventsStreamUrl(scope === ORPHAN || scope === ACTIVE_PROJECTS ? '' : scope));
    source = stream;
    let last;
    stream.addEventListener('open', () => {
      if (stream === source) status('列表推送已连接');
    });
    stream.addEventListener('error', () => {
      if (stream === source) status(stream.readyState === EventSource.CLOSED ? '列表定时刷新' : '列表重连中');
    });
    stream.addEventListener('snapshot', event => {
      if (stream !== source) return;
      let snap;
      try { snap = JSON.parse(event.data); } catch { return; }
      if (!snap || typeof snap !== 'object') return;
      // 快照只覆盖订阅范围最近至多 24 条，不能据此展示当前筛选或全机的活跃数。
      status('列表实时更新');
      const key = JSON.stringify([snap.jobs || [], snap.pipeline_runs || []]);
      if (last !== undefined && key !== last && !document.hidden && canRefresh()) refresh();
      last = key;
    });
  }

  return (project, failed) => {
    if (signal.aborted) return;
    listFailed = failed;
    if (scope === project) return status();
    close();
    scope = project;
    connect();
  };
}
