// 零依赖，node tools/shot_filename_check.mjs。镜号和集号刻意不同，避免身份混淆。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// 仓库没有 package.json。旧版 Node 会把 .js 当作 CommonJS，显式按 ES 模块加载同一份纯函数。
const source = readFileSync(new URL('../app/frontend/js/shot-filename.js', import.meta.url));
const { parseShotFilename } = await import('data:text/javascript;base64,' + source.toString('base64'));

const recognized = [
  ['01.mp4', 1], ['001_雨夜.mp4', 1], ['0003-转身.MP4', 3], ['Shot003_v2.mp4', 3],
  ['镜头 03.mp4', 3], ['第3镜.mp4', 3], ['第２集＿第０３镜.mp4', 3],
  ['第二集/第十一镜.mp4', 11], ['第十镜.mp4', 10], ['第九十九镜.mp4', 99],
  ['S01E02_Shot003.mp4', 3], ['E02_S03.mp4', 3], ['EP02_003.mp4', 3],
  ['S01E02Shot003.mp4', 3], ['Episode 02/shot-03/final_v4.mp4', 3],
  ['2026-10-01/07.mp4', 7], ['20260317/E02_S03/cloud.mp4', 3],
  ['素材\\第二集\\分镜13\\final.mp4', 13], ['镜头004/04.mp4', 4],
  ['cloud_Shot03_seed_42_v8.mp4', 3], ['seed12345_镜头3_00001_.mp4', 3],
  ['Wan2.2-T2V_Shot003_00001_.mp4', 3], ['Wan_2.2_Shot007_Seed_1234.mp4', 7],
  ['2026-12-16_14-20-25_shot03.mp4', 3], ['shot10_16fps_640x352.mp4', 10],
  ['03_v2.1.mp4', 3], ['03_seed_42.mp4', 3], ['shot_601.mp4', 601],
  ['Shot001_20261216.mp4', 1], ['E02shot03.mp4', 3], ['第02集/001.mp4', 1],
  ['S01/E02/Shot003.mp4', 3], ['S01E02/003.mp4', 3], ['E02S03v2.mp4', 3],
  ['E02v2_shot03v2.mp4', 3], ['第3镜_第2版.mp4', 3], ['镜头03_版本_2.1.mp4', 3],
  ['镜头003_版本2/成稿.mp4', 3], ['镜头3_第2版_2026-01-02.mp4', 3],
  ['Shot03ver2.mp4', 3], ['E02version2_S03v2.mp4', 3], ['第3镜_第二版.mp4', 3],
  ['EP02Final_Shot003.mp4', 3], ['S01E02Final/Shot003.mp4', 3], ['001 镜.mp4', 1],
  ['Wan2.2-I2V-14B-FP8_E4M3FN_Shot03_00001_.mp4', 3], ['FP8_E5M2_shot03.mp4', 3],
  ['Seedance2.0_E2E_shot03.mp4', 3, 1], ['Wan2.2_E2V_shot03.mp4', 3, 1],
  ['2026-01-02_EP02/03.mp4', 3],
];
const ambiguous = [
  '', '0.mp4', '000.mp4', '-1.mp4', '2026.mp4', '010203.mp4', '2026-12-16.mp4',
  '1234567890123.mp4', '20261216/01/output.mp4', '01_02.mp4', '1.2.mp4',
  'clip_v3.mp4', 'screenshot003.mp4', 'seed123.mp4', 'scene02.mp4', 'EP02.mp4',
  'v2_00001_.mp4', 'Wan2.2-720p_1234567.mp4', 'S03.mp4', '01_雨夜_03.mp4',
  '镜头02/03.mp4', 'shot004/shot003.mp4', 'EP02_Shot004_镜头03.mp4',
  'shot004-shot005.mp4', '第1镜到第2镜.mp4', 'Shot01-02.mp4', '02_shot03.mp4',
  'shot9007199254740993.mp4', '第零镜.mp4', '第一二镜.mp4', '眼镜03.mp4',
  '2026-01-02.mp4', 'S01E02.mp4', 'S01E02/版本2.mp4', '第3镜_第2版_004.mp4',
  '镜头003到004.mp4', '第3镜至第4.mp4', '第3至4镜.mp4', 'Shot01–02.mp4',
  'Shot01—02.mp4', 'Shot01+02.mp4', 'Shot01～02.mp4', '镜头01、02.mp4',
  '镜头01-02/成稿.mp4', 'S01E02/Shot001—002/output.mp4',
  '第一至3镜.mp4', '第3镜到第四.mp4', '镜头3至四镜.mp4', '镜头3—四镜.mp4',
  '3v2方案.mp4', 'v1.23镜头.mp4', 'v2镜头.mp4', 'seed123镜头.mp4',
  '001 镜-2.mp4', 'EP02_001 镜-2.mp4', '001 镜—2.mp4', 'EP02-03/04.mp4',
];
const foreign = [
  'S01E03_Shot003.mp4', 'E03_S04.mp4', 'EP01_003.mp4', 'EP01Shot003.mp4',
  '第1集/镜头 03.mp4', '第三集-第3镜.mp4', '第2集/EP03/Shot004.mp4',
  'EP02/E03_SHOT01.mp4', 'EP08/无镜号.mp4',
  'E03v2_shot3.mp4', 'E03shot03.mp4', 'S01E03v2/shot03v2.mp4', 'E03S03v2.mp4',
  '第03集/001.mp4', '第03集_E02_S03.mp4', 'S01E03.mp4',
  'EP03ver2_Shot003.mp4', 'EP03version2_Shot003.mp4', '第一百集/shot03.mp4',
  'EP03Final_Shot003.mp4', 'S01E03Final/Shot003.mp4', 'E03Final_Shot003.mp4',
  'EP03A_Shot003.mp4', '第1至2集/03.mp4', '第1至2集_03.mp4', '第一到二集/03.mp4',
];

for (const [path, seq, episode = 2] of recognized) {
  assert.deepEqual(parseShotFilename(path, episode), { seq, reason: '', foreign: false }, path);
}
for (const path of [...ambiguous, ...foreign]) {
  const result = parseShotFilename(path, 2);
  assert.equal(result.seq, null, path);
  assert.equal(result.foreign, foreign.includes(path), path);
  assert.ok(result.reason.trim(), path);
}
console.log('通过 · 镜号', recognized.length, '· 未识别或歧义', ambiguous.length, '· 错集', foreign.length);
