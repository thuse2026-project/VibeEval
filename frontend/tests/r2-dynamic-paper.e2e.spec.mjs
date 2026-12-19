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

test('the recovered session routes an admitted candidate even from the plain entry page or a stale bookmark', async ({ page }) => {
  const session = {
    session_id: 'pinned', status: 'admitted', workspace_mode: 'r2', candidate: { id: 'id', name: '考生' },
    exam_info: { id: 'exam', title: '自选试卷', duration_minutes: 35 }, started_at: null, deadline_at: null,
  }
  await page.route('**/api/v1/sessions/current', route => route.fulfill({ json: session }))
  await page.route('**/api/v1/sessions/pinned/exam-access', route => route.fulfill({ status: 503, json: { detail: '模拟考试' } }))
  await page.goto('/entry')
  await expect(page.getByRole('link', { name: '进入工作台 / 恢复答卷' })).toHaveAttribute('href', '/r2-workspace')
  await page.goto('/workspace')
  await expect(page).toHaveURL(/\/r2-workspace$/)
  await expect(page.getByText(/修复会议室预约/)).toHaveCount(0)
  session.workspace_mode = 'legacy'
  await page.goto('/entry?mode=r2')
  await expect(page.getByRole('link', { name: '进入工作台 / 恢复答卷' })).toHaveAttribute('href', '/workspace')
  await page.goto('/r2-workspace')
  await expect(page).toHaveURL(/\/workspace$/)
})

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

test('both authored Datasette kinds send only the server-selected public test and omit fixed-paper probes', async ({ page }) => {
  for (const [index, kind] of ['feature_extension', 'bug_fix'].entries()) {
    await page.unrouteAll()
    const stage = { id: 'stage-' + index, key: 'item-' + (index + 1), kind, title: '动态编程题', status: 'active', receipt: null }
    const phase = 'phase-' + index
    const path = '/api/v2/phases/' + phase
    const state = attempt(stage, [stage], phase, ['read_repository', 'write_repository', 'use_terminal'])
    state.current_phase.public_test_profile = 'datasette_unittest_v1'
    state.next_action = 'finish_phase'
    await mockEntry(page, state, {
      [path + '/files']: { files: [{ path: 'README.md', readonly: true }, { path: 'tests/test_public.py', readonly: true }] },
      [path + '/questions']: { items: [{ body: '动态编程题' }] },
      [path + '/file']: { path: 'README.md', content: '# 编程任务', version: 1 },
    })
    await page.routeWebSocket('**/terminal', () => {})
    const requests = []
    await page.route('**/test-run', route => {
      requests.push([new URL(route.request().url()).pathname, route.request().method(), route.request().postDataJSON()])
      return route.fulfill({ json: { run_id: phase, status: 'failed', exit_code: 1, output: 'FAILED ' + phase,
        output_truncated: false, code_version: 'a'.repeat(64), evidence_recorded: true } })
    })
    await page.goto('/r2-workspace')
    await expect(page.locator('.editor-file-status')).toContainText('README.md')
    await page.getByRole('button', { name: '运行并记录测试' }).click()
    const panel = page.locator('.r2-verification')
    await expect(panel).toContainText('FAILED ' + phase)
    await expect(panel).toContainText('测试未通过')
    await expect(panel).not.toContainText('复现业务行为')
    await expect(panel.getByRole('button', { name: '查看公开测试' })).toBeVisible()
    await expect(panel.getByRole('button', { name: '打开回归测试' })).toHaveCount(0)
    expect(requests).toEqual([[path + '/test-run', 'POST', {}]])
  }
})

test('a plugin reading question selects the reading workspace with an arbitrary key', async ({ page }) => {
  const stage = { id: 'read-stage', key: 'repo-v7', kind: 'repository_understanding', ordinal: 1, title: '阅读新仓库', status: 'active', receipt: null }
  const state = attempt(stage, [stage], 'read-phase', ['read_repository', 'edit_notes', 'read_notes'])
  state.current_phase = { ...state.current_phase, key: 'explore', title: '仓库探索' }
  state.next_action = 'finish_phase'
  await mockEntry(page, state, {
    '/api/v2/phases/read-phase/files': { files: [{ path: 'LICENSE' }, { path: 'app.py' }, { path: 'repository/README.md' }] },
    '/api/v2/phases/read-phase/file': { content: '# Plugin repository' },
    '/api/v2/phases/read-phase/notes': { value: '', revision: 0 },
    '/api/v2/phases/read-phase/questions': { items: [{ id: 'explore', body: '请追踪 **查询缓存** 的失效条件。' }] },
  })

  await page.goto('/r2-workspace')
  await expect(page.getByText('第 1 / 1 题 · 阅读新仓库')).toBeVisible()
  await expect(page.locator('.editor-file-status')).toContainText('repository/README.md')
  await expect(page.locator('.reading-task strong')).toHaveText('查询缓存')
  await page.getByRole('button', { name: '打开 note.md 记录探索笔记' }).click()
  await expect(page.locator('.editor-file-status')).toContainText('note.md')
  await expect(page.locator('.ide-terminal')).toHaveCount(0)
})

test('reading material prefers actual source and restores navigation only inside the same attempt and phase', async ({ page }) => {
  const stage = { id: 'read-stage', key: 'repo-v7', kind: 'repository_understanding', title: '阅读', status: 'active', receipt: null }
  const files = [{ path: 'LICENSE.txt' }, { path: 'core', is_dir: true }, { path: 'core/main.py' }, { path: 'core/config.py' }]
  const state = attempt(stage, [stage], 'research', ['read_repository', 'read_notes', 'edit_notes'])
  state.current_phase = { ...state.current_phase, key: 'explore', title: '探索' }
  await mockEntry(page, state, {
    '/api/v2/phases/research/files': { files },
    '/api/v2/phases/research/file': { content: 'def main(): pass' },
    '/api/v2/phases/research/notes': { value: '', revision: 0 },
    '/api/v2/phases/research/questions': { items: [{ body: '先读源码。' }] },
  })
  await page.goto('/r2-workspace')
  await expect(page.locator('.editor-file-status')).toContainText('core/main.py')
  await page.unrouteAll()
  const answers = attempt(stage, [stage], 'independent', ['read_repository', 'read_notes', 'edit_answers'])
  answers.current_phase = { ...answers.current_phase, key: 'answer', title: '独立作答' }
  await mockEntry(page, answers, {
    '/api/v2/phases/independent/files': { files },
    '/api/v2/phases/independent/file': { content: 'def read(): pass' },
    '/api/v2/phases/independent/notes': { value: '探索时记录', revision: 1 },
    '/api/v2/phases/independent/questions': { items: [
      { id: 'q1', title: '第一问', body: '参数 `lookup("  a  ")`' }, { id: 'q2', title: '第二问', body: '返回值' },
    ] },
    '/api/v2/phases/independent/answers': { q2: { value: '已经保存', revision: 3 } },
  })
  await page.reload()
  await expect(page.getByText('探索时记录')).toBeVisible()
  expect(await page.locator('.answer-paper .task-document code').first().innerText()).toBe('lookup("  a  ")')
  await page.getByRole('button', { name: '下一问' }).click()
  await page.getByRole('button', { name: '只读源码' }).click()
  const picker = page.getByRole('combobox', { name: '文件' })
  await expect(picker).toHaveValue('core/main.py')
  await picker.selectOption('core/config.py')
  await page.getByLabel('自动换行').check()
  await page.reload()
  await expect(page.getByRole('heading', { name: '第二问' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: '回答' })).toHaveValue('已经保存')
  await expect(picker).toHaveValue('core/config.py')
  await expect(page.getByLabel('只读文件内容')).toHaveAttribute('data-wrap', 'true')
  await expect(page.getByRole('textbox', { name: '发送给 Agent' })).toHaveCount(0)
  answers.attempt_id = 'another-attempt'
  await page.reload()
  await expect(page.getByRole('heading', { name: '第一问' })).toBeVisible()
  await expect(page.getByText('探索时记录')).toBeVisible()
  await page.getByRole('button', { name: '只读源码' }).click()
  await expect(picker).toHaveValue('core/main.py')
  await expect(page.getByLabel('自动换行')).not.toBeChecked()
})

test('a self-composed code-review inspect phase loads and displays its public question body', async ({ page }) => {
  const stage = { id: 'review-stage', key: 'item-1', kind: 'code_review', ordinal: 1, title: 'TinyDB 代码审阅', status: 'active', receipt: null }
  const state = attempt(stage, [stage], 'review-inspect', ['read_repository'])
  state.current_phase = { ...state.current_phase, key: 'inspect', title: '阅读源码' }
  state.next_action = 'submit_stage'
  const body = '# 审阅要求\n\n请审阅 `repository/tinydb/table.py`，重点判断查询和删除行为。'
  await mockEntry(page, state, {
    '/api/v2/phases/review-inspect/files': { files: [{ path: 'COPYING' }, { path: 'repository/tinydb/table.py' }] },
    '/api/v2/phases/review-inspect/file': { content: 'class Table: pass' },
    '/api/v2/phases/review-inspect/questions': { items: [{ id: 'inspect-brief', title: '审阅要求', body }] },
  })

  await page.goto('/r2-workspace')
  await expect(page.getByRole('heading', { name: '审阅要求' })).toBeVisible()
  await expect(page.locator('.editor-file-status')).toContainText('repository/tinydb/table.py')
  await expect(page.locator('.reading-task')).toContainText('repository/tinydb/table.py')
  await expect(page.locator('.reading-task')).toContainText('查询和删除行为')
  await expect(page.locator('.ide-terminal')).toHaveCount(0)
})

test('a self-composed code-review report phase keeps the existing findings report form', async ({ page }) => {
  const stage = { id: 'review-stage', key: 'item-1', kind: 'code_review', ordinal: 1, title: 'TinyDB 代码审阅', status: 'active', receipt: null }
  const state = attempt(stage, [stage], 'review-answer', ['read_repository', 'edit_answers'])
  state.current_phase = { ...state.current_phase, key: 'review', title: '填写缺陷报告' }
  state.next_action = 'submit_stage'
  await mockEntry(page, state, {
    '/api/v2/phases/review-answer/questions': { items: [{ id: 'findings', title: '独立代码审阅', body: '请独立审阅 __hash__ 与 `__eq__`。\n\n请按 findings 格式提交审阅结论。\n\n最多五条，__格式__ 与 **理由** 均需核对。' }] },
    '/api/v2/phases/review-answer/answers': {},
    '/api/v2/phases/review-answer/files': { files: [{ path: 'repository/tinydb/table.py' }] },
    '/api/v2/phases/review-answer/file': { content: 'class Table: pass' },
  })

  await page.goto('/r2-workspace')
  await expect(page.getByLabel('审阅结论')).toBeVisible()
  const full = page.locator('.reading-answer .task-document')
  await expect(full).toContainText('请独立审阅 __hash__ 与 __eq__')
  await expect(full).toContainText('请按 findings 格式')
  await expect(full).toContainText('最多五条')
  await expect(full.locator('strong')).toHaveText(['格式', '理由'])
  await expect(full.locator('code')).toHaveText(['__hash__', '__eq__'])
  await expect(page.getByRole('button', { name: '添加问题报告' })).toBeVisible()
  await page.getByRole('button', { name: '添加问题报告' }).click()
  await expect(page.getByLabel('位置')).toBeVisible()
  await expect(page.getByLabel('根因解释')).toBeVisible()
})

test('a TinyDB findings report survives refresh and is saved before stage submission', async ({ page }) => {
  const stage = { id: 'review-stage', key: 'item-1', kind: 'code_review', ordinal: 1, title: 'TinyDB 代码审阅', status: 'active', receipt: null }
  let submitted = false
  let saved = { revision: 0, value: null }
  let submittedReport = null
  const now = Math.floor(Date.now() / 1000)
  const state = () => ({
    ...attempt(stage, [stage], 'review-answer', submitted ? [] : ['read_repository', 'edit_answers']),
    status: submitted ? 'completed' : 'running',
    state_version: submitted ? 2 : 1,
    next_action: submitted ? null : 'submit_exam',
    current_phase: { id: 'review-answer', key: 'review', title: '填写缺陷报告', status: submitted ? 'closed' : 'active', deadline_at: submitted ? null : now + 1200 },
  })
  await page.route(/\/(api\/v[12]\/|r2-preview\/model)/, async route => {
    const url = new URL(route.request().url())
    const path = url.pathname
    if (path === '/r2-preview/model') return route.fulfill({ json: { configured: true } })
    if (path.endsWith('/sessions/current')) return route.fulfill({ json: { session_id: 'candidate' } })
    if (path.endsWith('/exam-access') || path.endsWith('/attempts/current')) return route.fulfill({ json: state() })
    if (path.endsWith('/questions')) return route.fulfill({ json: { items: [{ id: 'findings', title: '独立代码审阅', body: '审阅 TinyDB。' }] } })
    if (path.endsWith('/answers') && route.request().method() === 'GET') return route.fulfill({ json: saved.value ? { findings: saved } : {} })
    if (path.endsWith('/answers/findings') && route.request().method() === 'PUT') {
      saved = { revision: saved.revision + 1, value: route.request().postDataJSON().value }
      return route.fulfill({ json: { ...saved, saved_at: now } })
    }
    if (path.endsWith('/files')) return route.fulfill({ json: { files: [{ path: 'repository/tinydb/table.py' }] } })
    if (path.endsWith('/file')) return route.fulfill({ json: { content: 'class Table: pass' } })
    if (path.endsWith('/stages/review-stage/submit')) {
      submittedReport = saved.value
      submitted = true
      return route.fulfill({ json: { id: 'receipt-review', close_reason: 'manual' } })
    }
    return route.fulfill({ status: 404, json: { detail: { code: 'NOT_FOUND' } } })
  })

  await page.goto('/r2-workspace')
  await page.getByLabel('审阅结论').selectOption('found')
  await page.getByRole('button', { name: '添加问题报告' }).click()
  await page.getByLabel('位置').fill('Table.search')
  await page.getByLabel('触发条件').fill('查询包含不存在的字段')
  await page.getByLabel('实际行为').fill('抛出异常')
  await page.getByLabel('期望行为').fill('忽略缺失字段并继续查询')
  await page.getByLabel('根因解释').fill('字段访问未处理缺失键')
  await expect.poll(() => saved.value?.reports?.[0]?.cause).toBe('字段访问未处理缺失键')

  await page.reload()
  await expect(page.getByLabel('审阅结论')).toHaveValue('found')
  await expect(page.getByLabel('位置')).toHaveValue('Table.search')
  await expect(page.getByLabel('触发条件')).toHaveValue('查询包含不存在的字段')
  await expect(page.getByLabel('实际行为')).toHaveValue('抛出异常')
  await expect(page.getByLabel('期望行为')).toHaveValue('忽略缺失字段并继续查询')
  await expect(page.getByLabel('根因解释')).toHaveValue('字段访问未处理缺失键')

  page.once('dialog', dialog => dialog.accept())
  await page.getByRole('button', { name: '提交整场考试' }).click()
  await expect(page.getByRole('heading', { name: '答卷已提交' })).toBeVisible()
  expect(submittedReport).toEqual({
    conclusion: 'found',
    reports: [{ location: 'Table.search', trigger: '查询包含不存在的字段', actual: '抛出异常', expected: '忽略缺失字段并继续查询', cause: '字段访问未处理缺失键' }],
  })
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
    id: `stage-${index + 1}`, kind: index ? 'code_review' : 'repository_understanding', ordinal: index + 3, title: `题目 ${index + 1}`, status: index ? 'pending' : 'ready', receipt: null,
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
  await expect(page.getByLabel('考试须知')).toContainText('可以查看只读源码和笔记，不能修改笔记或使用 Agent')
  await expect(page.getByLabel('考试须知')).toContainText('代码审阅题')
  await expect(page.getByLabel('考试须知')).not.toContainText('编程题')
  await expect(page.locator('.exam-outline li')).toHaveCount(6)
  await expect(page.locator('.exam-outline .stage-number').first()).toHaveText('03')
  await expect(page.getByText('第三、四题各有主观题')).toHaveCount(0)
})
