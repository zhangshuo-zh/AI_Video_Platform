/** 从成片复制、返工重合成和失败后再建共用。只复用设置，素材和字幕由对应流程决定。 */
export function useOutputSettings(modal, source) {
  const q = s => modal.querySelector(s);
  const episode = q('#cp-ep'), mode = q('#cp-mode'), size = q('#cp-res'), fps = q('#cp-fps');
  const ducking = q('#cp-ducking'), foley = q('#cp-foley');
  const original = q('#cp-source-audio');
  const gains = [...modal.querySelectorAll('[data-cp-gain]')];
  const params = source.params;
  if (!params || ![...episode.options].some(o => Number(o.value) === source.episode_id)) {
    throw new Error('原版所属分集已不可用，请刷新后核对。');
  }
  const saved = [episode, mode, size, fps, ducking, original, foley, ...gains].map(el => [el, el.value, el.checked]);
  const extra = [];
  episode.value = source.episode_id;
  mode.value = params.mode === 'animatic' ? 'animatic' : 'standard';
  episode.disabled = mode.disabled = true;
  if (params.width && params.height) {
    const option = new Option(`沿用 ${params.width}×${params.height}`, 'original');
    size.add(option);
    extra.push(option);
    size.value = 'original';
  } else size.value = 'auto';
  if (params.fps && ![...fps.options].some(o => Number(o.value) === params.fps)) {
    const option = new Option(`${params.fps} fps`, params.fps);
    fps.add(option);
    extra.push(option);
  }
  fps.value = params.fps || 24;
  original.value = params.source_audio || 'off';
  ducking.checked = params.bgm_ducking !== false;
  for (const el of gains) el.value = params.audio_gains_db?.[el.dataset.cpGain] ?? 0;
  foley.checked = false;

  return {
    apply(body) {
      if (size.value !== 'original') return body;
      return { ...body, width: params.width, height: params.height };
    },
    restore() {
      extra.forEach(o => o.remove());
      episode.disabled = mode.disabled = false;
      saved.forEach(([el, value, checked]) => {
        el.value = value;
        if (el.type === 'checkbox') el.checked = checked;
      });
    },
  };
}
