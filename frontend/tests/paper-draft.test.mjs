import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const source = readFileSync(new URL('../src/admin/submissions/paperDraft.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } });
const { bankUrl, composeUrl, loadDraft, removeDraft, saveDraft } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`);

test('returning from authoring restores only this examiner’s draft and keeps question order and retry identity', () => {
  const data = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key),
  } });
  try {
    const items = ['B-v2', 'A-v2'].map(question_version_id => ({
      question_version_id, title: '同名题', kind: 'feature_extension', repository_id: 'repo', source_commit: 'c'.repeat(40), import_status: 'ready',
    }));
    const draft = { selection: { items, sameRepository: true }, name: '考生', expiry: '2026-12-20T18:00', requestKey: 'first-attempt' };
    saveDraft('author', 'draft-one', draft);
    for (const path of [bankUrl('mine', 'draft-one'), composeUrl('draft-one', 'mine')]) {
      const params = new URL(path, 'http://localhost').searchParams;
      assert.deepEqual([...params.keys()].sort(), ['draft', 'scope']);
      assert.deepEqual(loadDraft('author', params.get('draft')), draft);
      assert.equal(loadDraft('reader', params.get('draft')), null);
    }
    removeDraft('reader', 'draft-one');
    assert.deepEqual(loadDraft('author', 'draft-one'), draft);
    removeDraft('author', 'draft-one');
    assert.equal(loadDraft('author', 'draft-one'), null);
  } finally {
    if (original) Object.defineProperty(globalThis, 'sessionStorage', original);
    else delete globalThis.sessionStorage;
  }
});
