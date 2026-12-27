/** 路由释放时移除全局监听。一次性预约可在切入后台时撤销定时器。 */
export function bindPollVisibility(signal, onVisible, onHidden) {
  if (!signal || signal.aborted) return;
  const resume = () => {
    if (document.hidden) return onHidden?.();
    onVisible();
  };
  document.addEventListener('visibilitychange', resume);
  signal.addEventListener('abort', () => {
    document.removeEventListener('visibilitychange', resume);
  }, { once:true });
}

/** Refresh visible views and recheck on return. The caller owns the abort signal. */
export function pollWhileVisible(task, delay, signal) {
  if (!signal || signal.aborted) return;
  let busy = false;
  async function check() {
    if (document.hidden || signal.aborted || busy) return;
    busy = true;
    try { await task(); }
    finally { busy = false; }
  }
  const timer = window.setInterval(() => {
    if (document.hidden) return;
    check();
  }, delay);
  bindPollVisibility(signal, check);
  signal.addEventListener('abort', () => clearInterval(timer), { once:true });
}
