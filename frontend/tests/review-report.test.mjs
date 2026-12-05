import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import ts from 'typescript'

const source = readFileSync(new URL('../src/shared/reviewReport.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
})
const { isReviewReport } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

test('format only reports whose entire sealed content can be displayed', () => {
  const row = { location: 'Table.insert', trigger: '', actual: '', expected: '', cause: '' }
  const report = { conclusion: 'found', reports: [row, row] }
  assert.ok(isReviewReport(report))
  assert.ok(isReviewReport({ conclusion: 'none', reports: [] }))
  assert.ok(isReviewReport({ conclusion: 'undecided', reports: [] }))
  for (const answer of [
    null, '', '文字答卷', { ...report, conclusion: 'unknown' },
    { ...report, notes: '旧版附注' },
    { ...report, reports: [{ ...row, reference: '额外的原始证据' }] },
    { ...report, reports: [{ location: '部分历史字段' }] },
    { ...report, reports: [{ ...row, location: null }] },
  ]) assert.equal(isReviewReport(answer), false)
})
