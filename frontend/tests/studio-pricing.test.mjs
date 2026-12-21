import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const source = readFileSync(new URL('../src/admin/submissions/studioPricing.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } });
const { money, amountLabel, tokenLabel, initialChoice, selectedModel } = await import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'));

test('reference amounts round once, keep tiny nonzero costs visible and separate currencies', () => {
  assert.equal(money('CNY', '1.4654904'), '¥1.4655');
  assert.equal(money('CNY', '0.08752986'), '¥0.0875');
  assert.equal(money('USD', '0.000000099'), '< US$0.0001');
  assert.equal(money('USD', '0.00005'), 'US$0.0001');
  assert.equal(money('CNY', '0.0001'), '¥0.0001');
  assert.equal(money('CNY', '9.99995'), '¥10.00');
  assert.equal(money('CNY', '3.03000'), '¥3.03');
  assert.equal(money('EUR', '6.101'), 'EUR 6.101');
  assert.equal(money('CNY', '99999999999999999.000049999'), '¥99999999999999999.00');
  assert.equal(amountLabel({ requests: 2, amounts: { USD: '0.15', CNY: '3' }, unknown: 0, gaps: 0, unpriced: 0 }), '¥3.00 + US$0.15');
});

test('pending, unpriced and incomplete receipts stay distinct from a zero balance', () => {
  const row = { requests: 1, pending: 1, unknown: 0, gaps: 0, unpriced: 0, amounts: {} };
  assert.equal(amountLabel(undefined, 'CNY'), '¥0.00');
  assert.equal(amountLabel(row, 'CNY'), '等待用量');
  assert.equal(tokenLabel(0, 0, row), '—');
  assert.equal(amountLabel({ ...row, requests: 0, pending: 0, gaps: 1 }), '待核对');
  assert.equal(amountLabel({ ...row, pending: 0, unpriced: 1 }), '待核对');
  assert.equal(amountLabel({ ...row, requests: 2, pending: 0, unknown: 1, amounts: { CNY: '2' } }), '部分 ¥2.00');
  const partial = { ...row, requests: 2, pending: 0, unknown: 1, bounded: 1, amounts: { CNY: '0.11' },
    ranges: { CNY: { low: '0.132', high: '0.145' } } };
  assert.equal(amountLabel(partial), '¥0.132 – ¥0.145');
  assert.equal(tokenLabel(0, 2, partial), '—');
  assert.equal(tokenLabel(2000, 1, partial), '2,000（部分）');
  assert.equal(tokenLabel(0, 0, partial), '0');
});

test('options come from the server and an unavailable saved selection never silently changes model', () => {
  const models = { options: [{ model: 'first', default_effort: 'low', efforts: [{ id: 'low' }] }] };
  assert.deepEqual(initialChoice(models), { model: 'first', effort: 'low' });
  assert.equal(selectedModel(models, initialChoice(models)), models.options[0]);
  for (const saved of [{ model: 'first', effort: 'max' }, { model: 'disabled', effort: 'low' }]) {
    assert.deepEqual(initialChoice(models, { ...saved, version: 1, allow_aihubmix: true }), saved);
    assert.equal(selectedModel(models, saved), undefined);
  }
  assert.equal(initialChoice({ options: [] }), undefined);
});
