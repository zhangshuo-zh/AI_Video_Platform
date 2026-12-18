/** 只从文件名或明确标号的目录提取镜号。是否存在这一个镜头由当前分镜表判定。 */
// EP03Final、S01E03Final 的英文后缀不影响集号。短写 E 排除 E4M3、E5M2、E2E、E2V 等模型标签。
const EPISODE = /(?:^|[^a-z0-9])(?:s\d+[-_.\s]*e(?:p(?:isode)?)?|ep(?:isode)?)[-_#.\s]*(\d+)/gi;
const SHORT_EPISODE = /(?:^|[^a-z0-9])e(?!\d(?:m\d|[ev](?:$|[^a-z0-9])))[-_#.\s]*(\d+)/gi;
const EPISODE_RANGE = /[\d零〇一二三四五六七八九十百千万两]+\s*[-~–—至到、+]\s*(?:第\s*)?[\d零〇一二三四五六七八九十百千万两]+\s*集/;
const SHOT = /(?:^|[^a-z0-9])shot[-_#.\s]*(\d+)(?=$|[^a-z0-9]|v(?:er|ersion)?\d)/gi;
const SHORT_SHOT = /(?:^|[^a-z0-9])s[-_#.\s]*(\d+)(?=$|[^a-z0-9]|v(?:er|ersion)?\d)/gi;
const ORDINAL = /第\s*([零〇一二三四五六七八九十百千万两]+)\s*(集|镜)/g;

// 常见中文序数限一至九十九。更复杂的写法保留给人工分配，不能截取末位。
function ordinal(_, text, unit) {
  const digit = c => '零一二三四五六七八九'.indexOf(c.replace('两', '二'));
  const tens = text.match(/^([一二三四五六七八九]?)十([一二三四五六七八九]?)$/);
  const n = tens ? (digit(tens[1]) || 1) * 10 + digit(tens[2]) : text.length === 1 ? digit(text) : 0;
  return '第' + (n > 0 ? n : 0) + unit;
}

function unmatched(reason, foreign = false) {
  return { seq: null, reason, foreign };
}

// 去掉生成器元数据之后，独立短数字还可能指向另一镜。如「Shot01—02」「第3镜到第4」。
function hasExtraNumber(text) {
  const rest = text
    .replace(/(?:^|[^a-z0-9])(?:wan|v|ver|version|seed|seedance|take|版本|种子)[-_.\s]*\d+(?:\.\d+)*/gi, ' ')
    .replace(/(?:第\s*)?\d+\s*版/g, ' ')
    .replace(/(?:19|20)\d{2}[-_.]\d{2}[-_.]\d{2}(?:[_ T-]\d{2}[-:.]\d{2}[-:.]\d{2})?/gi, ' ');
  return /(?:^|[^a-z0-9])0?\d{1,3}(?![a-z0-9])/i.test(rest)
    || /第\s*[一二三四五六七八九十两]+\s*(?:[-~–—至到]|$)/.test(rest)
    || /[-~–—至到]\s*第?\s*[一二三四五六七八九十两]+(?=\s*镜|$)/.test(rest);
}

export function parseShotFilename(path, episodeSeq) {
  const episodes = new Set();
  const shots = new Set();
  const episode = (_, digits) => {
    episodes.add(Number(digits));
    return ' ';
  };
  const shot = (match, digits) => {
    shots.add(Number(digits));
    // 与原始前缀保持同一偏移，不能把「001 镜-2」中的第二个数字一起截掉。
    return ' '.repeat(match.length);
  };
  const parts = String(path).normalize('NFKC').split(/[\\/]/);
  if (parts.some(part => EPISODE_RANGE.test(part))) return unmatched('多个集号无法对应单集', true);
  const stripEpisode = part => part.trim()
    .replace(ORDINAL, ordinal)
    .replace(EPISODE, episode)
    .replace(SHORT_EPISODE, episode)
    .replace(/(?:第\s*)?(\d+)\s*集/g, episode)
    .replace(/集号[-_#.\s]*(\d+)/g, episode);

  // 工程包 S01E02_Shot003 的 S01 是季号。简写 S03 只接受带集号的文件名。
  const label = part => (episodes.size ? part.replace(SHORT_SHOT, shot) : part)
    .replace(SHOT, shot)
    .replace(/(?:第\s*|^|[^a-z0-9.])(\d+)\s*号?镜(?:头)?/gi, shot)
    .replace(/(?:分镜|镜头|镜号|(?:^|[-_.\s])镜)[-_#.\s]*(\d+)/g, shot);
  const leaf = parts.pop();
  let ambiguous = false;
  for (const directory of parts) {
    const dir = stripEpisode(directory);
    const rest = label(dir);
    if (rest !== directory.trim() && hasExtraNumber(rest)) ambiguous = true;
  }
  const stem = stripEpisode(leaf).replace(/\.mp4$/i, '');
  for (const seq of episodes) {
    if (seq !== Number(episodeSeq)) return unmatched('集号与当前分集不符', true);
  }
  const labeled = label(stem);
  // 只把文件名前导的短数字当作无标签镜号，排除年份、长时间戳与生成器流水号。
  const plain = stem.match(/^(?:\s[-_.\s]*)?(0?\d{1,3})(?=$|[-_.\s])/);
  if (plain) shots.add(Number(plain[1]));
  if (!shots.size) return unmatched('未识别镜号');
  if (shots.size > 1) return unmatched('存在多个镜号');
  const [seq] = shots;
  if (!Number.isSafeInteger(seq) || seq <= 0) return unmatched('镜号无效');

  if (ambiguous || hasExtraNumber(plain ? labeled.slice(plain[0].length) : labeled)) {
    return unmatched('文件或目录中的数字有歧义');
  }
  return { seq, reason: '', foreign: false };
}
