import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const source = readFileSync(new URL('../src/admin/submissions/paperDraft.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } });
const { bankUrl, composeUrl, loadDraft, removeDraft, saveDraft } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`);

function usingStorage(run) {
  const data = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    getItem: key => data.get(key) ?? null, setItem: (key, value) => data.set(key, value), removeItem: key => data.delete(key),
  } });
  try {
    run(data);
  } finally {
    if (original) Object.defineProperty(globalThis, 'sessionStorage', original);
    else delete globalThis.sessionStorage;
  }
}

test('returning from authoring restores only this examiner’s draft and keeps question order and retry identity', () => {
  usingStorage(() => {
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
  });
});

test('PR 18 and current drafts use opposite mode flags on disk and a single flag in memory', () => {
  usingStorage(data => {
    const base = { selection: { items: [], sameRepository: null }, name: '', expiry: '', requestKey: 'request' };
    const key = 'vibeeval:paper:author:one';
    for (const fixed of [true, false]) {
      const current = { ...base, fixed };
      data.set(key, JSON.stringify({ ...base, customPaper: !fixed }));
      assert.deepEqual(loadDraft('author', 'one'), current);
      saveDraft('author', 'one', current);
      assert.deepEqual(JSON.parse(data.get(key)), { ...current, customPaper: !fixed });
      assert.deepEqual(loadDraft('author', 'one'), current);
      data.set(key, JSON.stringify(current));
      assert.deepEqual(loadDraft('author', 'one'), current);
      for (const customPaper of [fixed, null, 'false']) {
        data.set(key, JSON.stringify({ ...current, customPaper }));
        assert.equal(loadDraft('author', 'one'), null);
      }
    }
  });
});
