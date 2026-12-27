// node --test tools/test_extract_review.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { buildReview, draftOf, itemsOf, mergePlan } from '../app/frontend/js/views/extract-review.js';

function row(id, name, fields = {}, kind = 'character') {
  return {
    id, run_id: 3, kind, status: 'pending', payload: { name, ...fields },
    evidence: { quote: '雨还没停', start: 0, end: 4 },
  };
}
const rich = {
  id: 9, kind: 'character', name: '阿雨', aliases: ['小雨'],
  summary: '守夜人', consistency_prompt: '黑发', tags: ['老街'],
};

test('按角色、场景、道具原始字段生成新建草稿，默认不把推测的标签入库', () => {
  const person = row(1, ' 阿雨 ', {
    role: '主角', appearance: '撑伞', personality: '稳重', suggested_prompt: '青色风衣',
    aliases: ['小雨'], tags: ['未核实'],
  });
  assert.deepEqual(draftOf(person), {
    name: '阿雨', summary: '主角；撑伞；稳重', consistency_prompt: '青色风衣',
    aliases: ['小雨'], tags: [],
  });
  assert.equal(itemsOf(person).consistency, '青色风衣');
  const place = row(2, '码头', { time_of_day: '清晨', weather: '雨', description: '旧港' }, 'scene');
  assert.equal(draftOf(place).summary, '清晨；雨；旧港');
  const long = '纸'.repeat(700);
  assert.equal(draftOf(row(3, '伞', { description: long }, 'prop')).summary, long);
});

test('合并保持旧候选的简介与提示词，空目标给出两项补齐预览', () => {
  const item = row(1, '空人物', {
    summary: '补来的简介', consistency_prompt: '补来的提示词', aliases: ['旧名', '空人物', '旧名'],
  });
  const plan = mergePlan(item, { name: '空人物' });
  assert.deepEqual(plan.fills, ['简介', '一致性提示词']);
  assert.deepEqual(plan.keeps, []);
  assert.deepEqual(plan.aliases, ['旧名']);
  assert.equal(plan.summary, '补来的简介');
  assert.equal(plan.consistency, '补来的提示词');
});

test('合并保留原值、原标签与已有别名，不覆盖也不重复添加', () => {
  const source = row(1, '小雨', { role: '主角', appearance: '戴帽子', tags: ['未核实'] });
  const original = structuredClone(rich);
  const plan = mergePlan(source, rich);
  assert.deepEqual(plan.keeps, ['简介（已有，不会覆盖）', '一致性提示词（已有，不会覆盖）']);
  assert.deepEqual([plan.fills, plan.aliases, plan.tags], [[], [], []]);
  assert.equal(plan.summary, '守夜人');
  assert.equal(plan.consistency, '黑发');
  assert.deepEqual(rich, original);
});

test('合并已有角色不补戏份，场景不补时段与天气，保留非空原值', () => {
  const person = row(1, '守夜人', { role: '主角', appearance: '撑伞', personality: '稳重', aliases: ['甲', '甲'] });
  const plan = mergePlan(person, { name: '阿雨', consistency_prompt: ' ' });
  assert.equal(plan.summary, '撑伞；稳重');
  assert.equal(plan.consistency, ' ');
  assert.deepEqual(plan.aliases, ['守夜人', '甲']);
  const scene = row(2, '旧码头', { time_of_day: '夜', weather: '雨', description: '石阶' }, 'scene');
  assert.equal(mergePlan(scene, { name: '码头' }).summary, '石阶');
});

test('正名与别名分开提示，精确同名排在别名之前，同一目标只出现一次', () => {
  const data = [row(1, '阿雨', { aliases: ['小雨'] }), row(2, '小雨')];
  const reviews = buildReview(data, [{ ...rich, id: 2, name: '雨娘', aliases: ['阿雨'] }, rich]);
  assert.deepEqual(reviews.get(1).matches.map(m => [m.asset.id, m.reason, m.exact]),
    [[9, '同名', true], [2, '别名命中', true]]);
  assert.deepEqual(reviews.get(2).matches.map(m => m.reason), ['别名命中']);
  assert.equal(reviews.get(2).duplicate, true);
});

test('规范化、反向别名、共有别名与建议身份都需人工核对，不跨类型或模糊命中', () => {
  const data = [
    row(1, '小 雨'), row(2, '甲', { aliases: ['阿雨'] }), row(3, '乙', { aliases: ['小雨'] }),
    row(4, '丙', { identity_name: '阿雨' }), row(5, '阿雨', {}, 'prop'), row(6, '小雨儿'),
    row(7, 'Ａ０１'), row(8, 'Straße'),
  ];
  const reviews = buildReview(data, [rich,
    { ...rich, id: 10, name: 'a01', aliases: [] }, { ...rich, id: 11, name: 'STRASSE', aliases: [] }]);
  for (const id of [1, 2, 3, 4, 7, 8]) {
    const { matches, duplicate } = reviews.get(id);
    assert.equal(matches.length, 1);
    assert.equal(matches[0].exact, false);
    assert.equal(duplicate, true);
  }
  for (const id of [5, 6]) assert.equal(reviews.get(id).duplicate, false);
});

test('同批同类型的关联候选支持跨行串联且保留输入顺序，不跨批或引用已处理候选', () => {
  const data = [
    row(8, '雨娘'), row(3, '小雨'), row(4, '青年', { aliases: ['小 雨'], identity_name: '雨娘' }),
    { ...row(5, '雨娘'), run_id: 4 }, { ...row(6, '小雨'), status: 'merged' },
    row(7, '雨娘', {}, 'scene'), row(2, '码头', {}, 'scene'), row(9, '码 头', {}, 'scene'),
  ];
  const reviews = buildReview(data, []);
  assert.deepEqual(reviews.get(4).related.map(item => item.id), [8, 3]);
  assert.deepEqual(reviews.get(8).related.map(item => item.id), [3, 4]);
  assert.equal(reviews.get(8).duplicate, true);
  assert.deepEqual(reviews.get(2).related, [data.at(-1)]);
  for (const id of [5, 6, 7]) assert.deepEqual(reviews.get(id).related, []);
});

test('忽略不同空白和希腊文大小写，但拉丁字母有点 i 与无点 ı 不误判为同名', () => {
  const data = [row(1, '甲\u0085乙'), row(2, 'ᾀ'), row(3, 'I'), row(4, 'ı')];
  const assets = ['甲乙', 'ἀι', 'i'].map((name, id) => ({ id, name, kind: 'character' }));
  const reviews = buildReview(data, assets);
  assert.deepEqual([...reviews.values()].map(r => r.duplicate), [true, true, true, false]);
});

test('不同范围的同名资产同时列出，保留全局变更提示，不能按名字去重', () => {
  const item = row(1, '阿雨');
  const globalAsset = { ...rich, id: 1, project_id: null };
  const reviews = buildReview([item], [rich, globalAsset]);
  assert.equal(reviews.get(1).matches.length, 2);
  assert.ok(mergePlan(item, globalAsset).warnings.some(message => message.includes('全局资产')));
});

test('镜头展示序号与原文，不进入资产新建或重复名单', () => {
  const shot = row(1, '', { index: 2, scene: '阿雨', summary: '雨中转身' }, 'shot');
  const info = itemsOf(shot);
  assert.deepEqual([info.name, info.summary, info.quote, info.start, info.end],
    ['镜头 2', '雨中转身', '雨还没停', 0, 4]);
  assert.deepEqual(buildReview([shot], [rich]).get(1),
    { matches: [], related: [], valid: false, duplicate: false });
});

test('待处理、有原文和有效资产名才可新建，名称按 Unicode 字符计数', () => {
  const data = [
    row(1, '𠀀'.repeat(60)), row(2, '𠀀'.repeat(61)), row(3, ' '),
    { ...row(4, '甲'), evidence: {} }, { ...row(5, '乙'), status: 'accepted' },
    { ...row(6, '丙'), evidence: { quote: '  ' } }, { ...row(7, '丁'), payload: null },
  ];
  const reviews = buildReview(data, []);
  assert.deepEqual([...reviews.values()].map(review => review.valid),
    [true, false, false, false, false, false, false]);
  assert.equal(draftOf(data[6]).name, '');
});
