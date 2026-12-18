/** 交付质检和样本库共用成片四帧预览，读取失败时不替换为其他镜头。 */
import { sampleVideoFrame } from './video-frames.js';

export function previewStrip(strip, group, url, signal, loaded) {
  strip.replaceChildren(...group.times_ms.map((t, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.vqSeek = i;
    b.innerHTML = `<span>读取中…</span>图 ${i+1} · ${(t/1000).toFixed(3)}s`;
    sampleVideoFrame(url, { atMs: t, signal }).then(({ thumbnail }) => {
      if (!b.isConnected || signal.aborted) return;
      const img = new Image();
      img.onload = () => {
        if (b.isConnected && !signal.aborted) {
          loaded?.(i+1, thumbnail);
        }
      };
      img.src = thumbnail;
      img.alt = `第 ${group.shots[i < 2 ? 0 : group.shots.length-1]} 镜`;
      b.firstChild.replaceWith(img);
    }).catch(() => { if (b.isConnected && !signal.aborted) b.firstChild.textContent = '预览失败'; });
    return b;
  }));
}
