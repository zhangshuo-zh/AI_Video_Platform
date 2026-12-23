/** 编辑器与预览使用从片头计算的整数毫秒，不依赖系统语言或时区。 */
function stamp(ms) {
  const pair = n => String(Math.floor(n)).padStart(2,'0');
  return `${pair(ms/3600000)}:${pair(ms/60000%60)}:${pair(ms/1000%60)},${String(ms%1000).padStart(3,'0')}`;
}

export function serializeSrt(cues, total) {
  if (!cues.length) throw new Error('没有字幕，可切回自动字幕。');
  return [...cues].sort((a,b) => a.start_ms-b.start_ms).map(({start_ms:a,end_ms:b,text},i) => {
    if (!Number.isInteger(a) || !Number.isInteger(b) || a < 0 || b <= a || b > total)
      throw new Error(`第 ${i+1} 条的起止时间需落在本集内，且结束晚于开始。`);
    if (!text.trim() || /\n\s*\n|-->/.test(text.trim())) throw new Error(`请核对第 ${i+1} 条字幕，正文不能留空、含空行或时间箭头。`);
    return `${i+1}\r\n${stamp(a)} --> ${stamp(b)}\r\n${text.trim()}\r\n`;
  }).join('\r\n');
}

export function textAt(cues, ms) {
  return ms == null ? '' : cues.filter(c => c.start_ms<=ms && ms<c.end_ms).map(c => c.text).join('\n');
}
