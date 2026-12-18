/** 一次确认沿用同一个请求键，重选或新建时再生成。 */
export function requestKey(prefix) {
  return globalThis.crypto?.randomUUID?.() || `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
