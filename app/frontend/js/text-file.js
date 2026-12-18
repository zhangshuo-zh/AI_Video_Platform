/** 严格读取本地文稿／拆解。默默替换乱码会使原文证据和版本校验失效。 */
export function readUtf8File(file, signal) {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const reader = new FileReader();
    const abort = () => reader.abort();
    signal?.addEventListener('abort', abort, { once: true });
    reader.onloadend = () => signal?.removeEventListener('abort', abort);
    reader.onabort = () => reject(signal.reason);
    reader.onerror = () => reject(new Error('读取文件失败，请重试。'));
    reader.onload = () => {
      try {
        resolve(new TextDecoder('utf-8', { fatal: true }).decode(reader.result));
      } catch {
        reject(new Error('文件编码无法识别，请另存为 UTF-8。'));
      }
    };
    reader.readAsArrayBuffer(file);
  });
}
