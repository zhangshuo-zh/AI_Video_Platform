export function frameUrl(value, thumb = false) {
  // 首尾帧可能是外部 URL，浏览一面墙不应隐式访问外站。
  const path = String(value || '').trim().replace(/^\/files\//, '');
  if (!/^(shots\/)?\d+\/[^\\?#]+$/u.test(path) || path.split('/').some(x => !x || x === '.' || x === '..')) return '';
  return '/files/' + path.split('/').map(encodeURIComponent).join('/') + (thumb ? '?thumb=true' : '');
}
