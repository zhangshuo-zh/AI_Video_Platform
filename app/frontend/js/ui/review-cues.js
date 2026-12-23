/** 同一套分类用于时间轴、问题卡片和复核。旧批注有画面坐标。 */
export const subjects = { picture: '画面', sound: '声音', sync: '音画同步', timing: '节奏' };
export const spatial = row => (row?.subject || 'picture') === 'picture';
export function cueLabel(row) {
  const mix = row?.mix_revision;
  return (subjects[row?.subject] || subjects.picture) +
    (/^[0-9a-f]{64}$/.test(mix) ? ' · 工作混音 ' + mix.slice(0, 8) : '');
}
export function cueTime(ms) {
  const value = Math.max(0, Math.round(ms));
  return Math.floor(value / 60000) + ':' + String(Math.floor(value / 1000) % 60).padStart(2,'0') +
    '.' + String(value % 1000).padStart(3,'0');
}
