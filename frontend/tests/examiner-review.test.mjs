import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = readFileSync(new URL('../src/admin/submissions/reviewModel.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } });
const { draftProgress, groupCriteria, reviewFields, scoreLimit, stageStatus, storedReviewMatches } =
  await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`);

const line = (key, label, id = 'findings') => ({ key, answer_id: id, label, maximum: 10, group: 'answers' });

test('criterion headings collapse only adjacent shared prefixes, keeping the original grading keys and order', () => {
  const source = [line('a', '文档 · 缓存 · 定位'), line('b', '文档 · 缓存 · 触发'),
    line('c', '文档 · 读写 · 定位'), line('d', '文档 · 缓存 · 原因'), line('e', '文档 · 缓存 · 预期', 'other')];
  const result = groupCriteria(source, [{ id: 'findings', title: '报告' }, { id: 'other', title: '另一问' }]);
  assert.deepEqual(result.map(g => g.title), ['文档 · 缓存', '报告', '报告', '另一问']);
  assert.deepEqual(result[0].rows.map(r => r.label), ['定位', '触发']);
  assert.deepEqual(result.flatMap(g => g.rows.map(r => r.key)), ['a', 'b', 'c', 'd', 'e']);
  assert.equal(source[0].label, '文档 · 缓存 · 定位');
});

test('the draft subtotal excludes missing, over-limit, held and invalid nonzero answers', () => {
  const rows = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map(id => line(id, id, id));
  const scores = { a: '0', b: '1', c: '0.1', d: '0.2', e: '11', f: '6', g: '' };
  const answers = { a: '  ', b: { reports: [] }, c: { reports: [{ location: 'a.py' }] }, d: '答复', e: '证据', f: '保留原分' };
  assert.deepEqual(draftProgress(rows, scores, { f: true }, answers), { done: 3, held: 1, sum: 0.3, max: 70 });
  assert.equal(scoreLimit(rows[1], answers), 0);
  assert.equal(scoreLimit({ ...rows[0], group: 'process' }, {}), 10);
  assert.equal(stageStatus({ submission_id: 'submitted', score: 0 }), '0 分');
  assert.equal(stageStatus({ submission_id: 'submitted', score: null, needs_review: true }), '待复核');
  assert.equal(stageStatus({ submission_id: null, score: null }), '待交卷');
});

test('lost reply readback compares examiner fields and preserves immutable AI scores', () => {
  const draft = reviewFields({ 'process.total': '7.50' }, {}, { 'process.total': '  见文件 ' },
    { 'process.total': 'file:app.py' }, ' 核实过 ', true);
  assert.equal(draft.reason, '核实过');
  assert.deepEqual(draft.evidence_notes, { 'process.total': '见文件' });
  const sealed = { ...draft, scores: { 'q1.ai': 8, 'q2.ai': 7, 'process.total': 7.5 } };
  assert.equal(storedReviewMatches(sealed, draft), true);
  for (const overwrite of [{ scores: { 'process.total': 7 } }, { reason: '新理由' }, { gap_reviewed: false },
    { evidence_notes: {} }, { evidence_refs: { 'process.total': 'event:other' } }]) {
    assert.equal(storedReviewMatches({ ...sealed, ...overwrite }, draft), false);
  }
  const held = reviewFields({ a: '10' }, { a: true }, { a: ' 待核对 ', b: ' ' }, { a: 'event:one' }, '待定', false);
  assert.deepEqual(held.scores, { a: null });
  assert.deepEqual(held.evidence_notes, { a: '待核对' });
  assert.deepEqual(held.evidence_refs, {});
});
