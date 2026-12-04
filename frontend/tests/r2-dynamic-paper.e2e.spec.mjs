import { expect, test } from '@playwright/test'

async function mockEntry(page, state, extra = {}) {
  const responses = new Map([
    ['/api/v1/sessions/current', { session_id: 'candidate' }],
    ['/api/v1/sessions/candidate/exam-access', state],
    ['/api/v2/attempts/current', state],
    ['/r2-preview/model', { configured: true }],
    ...Object.entries(extra),
  ])
  await page.route(/\/(api\/v[12]\/|r2-preview\/model)/, route => {
    const url = new URL(route.request().url())
    const response = responses.get(url.pathname)
    return response
      ? route.fulfill({ json: response })
      : route.fulfill({ status: 404, json: { detail: 'not mocked' } })
  })
}

function attempt(stage, stages, phase, capabilities = []) {
  const now = Math.floor(Date.now() / 1000)
  return {
    attempt_id: 'dynamic-attempt', status: 'running', state_version: 1, server_now: now,
    current_stage: stage, stages, next_action: 'submit_exam', capabilities,
    current_phase: { id: phase, key: 'coding', title: '编程', status: 'active', deadline_at: now + 1200 },
  }
}

test('a plugin programming question selects the coding workspace by kind, not by key', async ({ page }) => {
  const first = { id: 'stage-one', key: 'same-plugin', kind: 'feature_extension', title: '第一题', status: 'submitted', receipt: { id: 'receipt-1', close_reason: 'manual' } }
  const second = { id: 'stage-two', key: 'same-plugin', kind: 'feature_extension', ordinal: 2, title: '第二题', status: 'active', receipt: null }
  const state = attempt(second, [first, second], 'phase-two', ['read_repository', 'write_repository'])
  await mockEntry(page, state, {
    '/api/v2/phases/phase-two/files': { files: [{ path: 'README.md', readonly: true }] },
    '/api/v2/phases/phase-two/questions': { items: [{ body: '# 动态编程题' }] },
    '/api/v2/phases/phase-two/file': { path: 'README.md', content: '# 第二题材料', version: 1 },
    '/api/v2/stages/stage-two/summary': { value: '', revision: 0 },
  })

  await page.goto('/r2-workspace')
  await expect(page.getByText('第 2 / 2 题 · 第二题')).toBeVisible()
  await expect(page.getByLabel('阶段进度')).toHaveText('2/2')
  await expect(page.locator('.editor-file-status')).toContainText('README.md')
  await expect(page.locator('.r2-verification')).toHaveCount(0)
})

test('a plugin reading question selects the reading workspace with an arbitrary key', async ({ page }) => {
  const stage = { id: 'read-stage', key: 'repo-v7', kind: 'repository_understanding', ordinal: 1, title: '阅读新仓库', status: 'active', receipt: null }
  const state = attempt(stage, [stage], 'read-phase', ['read_repository', 'edit_notes', 'read_notes'])
  state.current_phase = { ...state.current_phase, key: 'explore', title: '仓库探索' }
  state.next_action = 'finish_phase'
  await mockEntry(page, state, {
    '/api/v2/phases/read-phase/files': { files: [{ path: 'repository/README.md' }] },
    '/api/v2/phases/read-phase/file': { content: '# Plugin repository' },
    '/api/v2/phases/read-phase/notes': { value: '', revision: 0 },
  })

  await page.goto('/r2-workspace')
  await expect(page.getByText('第 1 / 1 题 · 阅读新仓库')).toBeVisible()
  await expect(page.locator('.editor-file-status')).toContainText('repository/README.md')
  await expect(page.locator('.ide-terminal')).toHaveCount(0)
})

test('an unknown question kind fails closed instead of exposing a workspace', async ({ page }) => {
  const stage = { id: 'unsafe-stage', key: 'untrusted-kind', title: '未知题', status: 'active', receipt: null }
  await mockEntry(page, attempt(stage, [stage], 'unsafe-phase', ['read_repository', 'write_repository', 'use_terminal']))

  await page.goto('/r2-workspace')
  await expect(page.getByRole('heading', { name: '暂不支持此题型' })).toBeVisible()
  await expect(page.getByRole('alert')).toContainText('安全题型')
  await expect(page.locator('.ide')).toHaveCount(0)
})

test('the admission notice uses the paper length instead of assuming four questions', async ({ page }) => {
  const stages = Array.from({ length: 6 }, (_, index) => ({
    id: `stage-${index + 1}`, kind: 'code_review', ordinal: index + 3, title: `题目 ${index + 1}`, status: index ? 'pending' : 'ready', receipt: null,
  }))
  const now = Math.floor(Date.now() / 1000)
  const state = {
    attempt_id: 'six-question-paper', status: 'admitted', state_version: 1, server_now: now,
    current_stage: { ...stages[0], ordinal: 1 }, stages, next_action: null, capabilities: [],
    current_phase: { id: 'pending-phase', key: 'inspect', title: '阅读', status: 'pending', deadline_at: null },
    transition_deadline_at: null, error_code: null,
  }
  await mockEntry(page, state)

  await page.goto('/r2-workspace')
  await expect(page.getByLabel('考试须知')).toContainText('本场共 6 题')
  await expect(page.locator('.exam-outline li')).toHaveCount(6)
  await expect(page.locator('.exam-outline .stage-number').first()).toHaveText('03')
  await expect(page.getByText('第三、四题各有主观题')).toHaveCount(0)
})
