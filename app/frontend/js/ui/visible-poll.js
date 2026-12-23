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
  const resume = () => {
    if (document.hidden) return;
    check();
  };
  document.addEventListener('visibilitychange', resume);
  signal.addEventListener('abort', () => {
    clearInterval(timer);
    document.removeEventListener('visibilitychange', resume);
  }, { once:true });
}
