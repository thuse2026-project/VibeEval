import { expect, test } from '@playwright/test';

async function setup(page) {
  const now = Math.floor(Date.now() / 1000);
  const meta = { current_template: null, can_create_paper: true };
  const reception = ['needs_review', 'awaiting_grade', 'awaiting_publish'].map((action, i) => ({
    id: 'room_00000' + i, candidate_name: '同名考生', created_at: now, admission_expires_at: now + 500,
    exam_title: '一份真实的多题考试'.repeat(6), stage_count: 4, exam_status: 'completed',
    grading: { graded: i + 2, total: 4, published: false, needs_review: !i, review_submission_id: 'receipt' + i },
    action,
  }));
  const data = {
    as_of: now, online: true, meta, todos: reception, recent: reception,
    counts: { invited: 8, in_progress: 25, completed: 71, needs_review: 1, awaiting_grade: 1, awaiting_publish: 1 },
    bank: { mine: 10, ready: 3 },
    tasks: [{ task_id: 'author_' + 'a'.repeat(32), item_key: 'q1', title: '修复编号恢复'.repeat(12),
      updated_at: now, kind: 'bug_fix', status: 'pending' }],
  };
  const state = { error: false, data, urls: [] };
  await page.route('**/api/v1/admin/**', route => {
    const url = new URL(route.request().url());
    state.urls.push(url);
    if (url.pathname.endsWith('/me')) return route.fulfill({ json: {
      name: '测试考官', username: 'test', server_time: now, expires_at: now + 3600,
    } });
    if (url.pathname.endsWith('/rooms')) return route.fulfill({ json: { meta,
      items: reception.filter(r => r.action === url.searchParams.get('status')), next_cursor: null } });
    if (url.pathname.endsWith('/home')) return route.fulfill(state.error
      ? { status: 503, json: { detail: '稍后重试' } } : { json: data });
    return route.fulfill({ status: 404, json: {} });
  });
  return state;
}

test('the personal homepage keeps the last successful snapshot and opens the selected queue', async ({ page }) => {
  const state = await setup(page);
  await page.goto('/admin');
  await expect(page).toHaveTitle('考官首页 · VibeEval');
  const queue = page.locator('.home-queue');
  const metric = page.locator('.home-metric[data-state=in_progress]');
  await expect(metric).toContainText('25');
  await expect(queue.getByRole('link', { name: /去复核/ })).toHaveAttribute('href', '/admin/r2/four/receipt0?room=room_000000');
  await queue.getByRole('button', { name: /待发布/ }).click();
  await expect(queue.getByRole('listitem')).toHaveCount(1);
  await expect(queue.getByText('核对成绩')).toBeVisible();
  state.error = true;
  await page.getByRole('button', { name: '刷新首页' }).click();
  await expect(page.getByRole('alert')).toContainText('稍后重试');
  await expect(page.getByText(/上次成功/)).toBeVisible();
  await expect(metric).toContainText('25');
  state.error = false;
  state.data.counts.in_progress = 24;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(metric).toContainText('24');
  await page.locator('.home-metric[data-state=needs_review]').click();
  await expect(page.getByLabel('考试状态')).toHaveValue('needs_review');
  await expect(page.getByRole('cell', { name: '同名考生' })).toBeVisible();
  expect(state.urls.findLast(u => u.pathname.endsWith('/rooms')).searchParams.get('status')).toBe('needs_review');
});

test('an unavailable dashboard never substitutes invented zeroes', async ({ page }) => {
  const state = await setup(page);
  state.error = true;
  await page.goto('/admin/r2');
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.locator('.home-metric')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '创建房间' })).toBeDisabled();
  state.error = false;
  await page.getByRole('button', { name: '重新读取' }).click();
  await expect(page.locator('.home-metric')).toHaveCount(4);
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByLabel('考生姓名').fill('林同学');
  await page.getByRole('navigation', { name: '考官导航' }).getByText('首页').click();
  await page.getByRole('link', { name: /继续编辑/ }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('林同学');
});

test('dashboard rows stay aligned after the longer list changes sides', async ({ page }) => {
  const { data } = await setup(page);
  await page.setViewportSize({ width: 1440, height: 930 });
  await page.goto('/admin/r2');
  const bounds = name => page.locator('.home-' + name).evaluate(node => {
    const { top, bottom } = node.getBoundingClientRect();
    return { top, bottom };
  });
  const checkRows = async () => {
    expect(await bounds('queue')).toEqual(await bounds('tools'));
    expect(await bounds('recent')).toEqual(await bounds('tasks'));
  };
  await expect(page.locator('.home-recent li')).toHaveCount(3);
  await checkRows();
  data.recent = data.recent.slice(0, 1);
  data.todos = [];
  Object.assign(data.counts, { needs_review: 0, awaiting_grade: 0, awaiting_publish: 0 });
  data.tasks = [1, 2, 3].map(i => ({ ...data.tasks[0], item_key: 'q' + i }));
  await page.getByRole('button', { name: '刷新首页' }).click();
  await expect(page.locator('.home-tasks li')).toHaveCount(3);
  await checkRows();
  await page.setViewportSize({ width: 841, height: 930 });
  await checkRows();
  await page.setViewportSize({ width: 840, height: 930 });
  expect(await bounds('tools')).toEqual(await bounds('tasks'));
  await page.setViewportSize({ width: 390, height: 844 });
  expect((await bounds('tools')).bottom).toBeLessThan((await bounds('tasks')).top);
});

test('empty authoring workspace explains only the available routes', async ({ page }) => {
  await setup(page);
  const home = { online: true, tasks: [], questions: [] };
  await page.route('**/api/v1/admin/r2/authoring', route => route.fulfill({ json: home }));
  await page.goto('/admin/r2/authoring');
  await expect(page.getByText('从一句命题想法开始')).toBeVisible();
  await expect(page.getByText(/勾选允许读取的源码/)).toBeVisible();
  await expect(page.getByRole('button', { name: '本地 Skill 命题' })).toBeVisible();
  home.online = false;
  await page.reload();
  await expect(page.getByText(/下载命题 Skill 并上传题包/)).toBeVisible();
  await expect(page.getByText('从一句命题想法开始')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '在线命题' })).toHaveCount(0);
});

test('first online question opens directly in setup and saving reveals the task list', async ({ page }) => {
  await setup(page);
  const id = 'author_' + 'd'.repeat(32);
  const usage = { requests: 0, input: 0, cached: 0, output: 0, uncertain: 0 };
  const items = [];
  await page.route('**/api/v1/admin/r2/authoring', route => route.fulfill({ json: { id } }));
  await page.route('**/api/v1/admin/r2/authoring/' + id + '/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/studio')) return route.fulfill({ json: { id, items, usage, active: null, sequence: 0 } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/drafts') && route.request().method() === 'POST') {
      const { goal, kind } = route.request().postDataJSON();
      items.push({ task_id: id, item_key: 'q1', kind, title: goal, status: 'source_required',
        stage: 'source_required', revision: 1, content: { kind, goal, conversation: [] }, history: [] });
    }
    if (items.length && /\/drafts(\/q1)?$/.test(path)) return route.fulfill({ json: items[0] });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/admin/r2');
  await page.getByRole('button', { name: /在线命题/ }).click();
  const goal = page.getByLabel('考查目标与边界');
  await expect(goal).toBeVisible();
  await expect(page.locator('.studio-side')).toHaveCount(0);
  await goal.fill('检查会议时间段是否有重叠');
  await page.reload();
  await expect(goal).toHaveValue('检查会议时间段是否有重叠');
  await expect(page.getByText('已恢复此标签页的目标文字，请重新核对题型、源码范围与授权。')).toBeVisible();
  await page.getByRole('radio', { name: /代码审阅/ }).check();
  await page.getByRole('button', { name: '上传源码 ZIP' }).click();
  await expect(page.getByLabel('仓库名称')).toBeVisible();
  await page.getByRole('button', { name: 'GitHub', exact: true }).click();
  await expect(page.getByLabel('GitHub 仓库')).toBeVisible();
  await expect(page.getByRole('button', { name: '让 Agent 分析' })).toBeDisabled();
  await page.setViewportSize({ width: 360, height: 780 });
  await page.getByRole('button', { name: '先保存' }).click();
  await expect(page.locator('.studio-list [aria-current]')).toContainText('代码审阅');
  await expect(page.locator('.studio-talk')).toContainText('检查会议时间段是否有重叠');
  await page.getByRole('button', { name: '添加题目' }).click();
  await expect(goal).toHaveValue('');
  await expect(page.locator('.studio-list')).toContainText('检查会议时间段是否有重叠');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
});

test('automatic authoring offers a checkpoint or changed instructions after a pause', async ({ page }) => {
  await setup(page);
  const id = 'author_' + 'f'.repeat(32);
  const job = { id: 'job_' + '1'.repeat(32), item_key: 'q1', revision: 3, action: 'draft',
    step: 'preliminary', status: 'cancelled', can_resume: true, repair_cycle: 1, repair_limit: 3 };
  let paused = false;
  const posts = [];
  await page.route('**/api/v1/admin/r2/authoring/' + id + '/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') {
      posts.push({ path, ...route.request().postDataJSON() });
      return route.fulfill({ status: 409, json: { detail: '测试拦截' } });
    }
    const item = { task_id: id, item_key: 'q1', title: '工单队列', kind: 'repository_understanding',
      stage: paused ? 'approved' : 'waiting', status: paused ? 'cancelled' : 'waiting', revision: paused ? 3 : 2 };
    if (path.endsWith('/studio')) return route.fulfill({ json: { id, items: [item],
      usage: { requests: 0, input: 0, cached: 0, output: 0 }, active: null, sequence: 0 } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    return route.fulfill({ json: { ...item, history: [], automatic: true, job: paused ? job : null,
      disputed_checks: job.error_code === 'UNRESOLVED_CHECK' ?
        [{ key: 'q2', predicted: [{ value: 9 }], actual: [{ value: 7 }], repeated: [{ value: 7 }] }] : [],
      content: { goal: '分析', conversation: [], decision: paused ? { text: '采用当前建议' } : null,
        proposal: { id: 'plan', phases: [], title: '工单队列', suggestion: '按优先级出队',
          summary: '队列行为', question: '是否包含空队列？' },
        document: job.action === 'validate' ? { questions: [{ title: '问一', checks: [] },
          { title: '问二', checks: [{ key: 'q2', name: '队列长度', expected: [{ value: 7 }] }] }] } : null,
        scope: { repository: 'demo', version: '12345678', files: ['queue.py'], writable: [] } } } });
  });
  await page.goto('/admin/r2/authoring/' + id + '/studio?item=q1');
  await expect(page.locator('.studio-materials')).toContainText('按优先级出队');
  await expect(page.getByText('是否包含空队列？')).toBeVisible();
  await page.getByRole('button', { name: '确认方案并自动命题' }).click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({ action: 'draft', decision_id: 'plan', revision: 2, confirm: true, auto_repair: true });
  paused = true;
  await page.reload();
  await expect(page.getByText('任务已暂停')).toBeVisible();
  const resume = page.getByRole('button', { name: '按原要求继续' });
  await resume.click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1]).toMatchObject({ action: 'draft', resume_id: job.id, revision: 3,
    path: '/api/v1/admin/r2/authoring/' + id + '/drafts/q1/runs' });
  expect(posts[1]).not.toHaveProperty('confirm');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('.studio-composer textarea').fill('空队列指定默认值');
  await page.reload();
  await expect(page.locator('.studio-composer textarea')).toHaveValue('空队列指定默认值');
  await expect(page.getByText('已恢复此标签页尚未发送的要求。')).toBeVisible();
  expect(posts).toHaveLength(2);
  await expect(resume).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole('button', { name: '更新要求并继续' }).click();
  await expect.poll(() => posts.length).toBe(3);
  expect(posts[2]).toMatchObject({ action: 'draft', revision: 3, decision_id: 'plan', confirm: true,
    message: '空队列指定默认值', auto_repair: true });
  expect(posts[2]).not.toHaveProperty('resume_id');
  Object.assign(job, { status: 'paused', error_code: 'BUDGET' });
  await page.reload();
  // The mocked 409 did not accept the message. A reload must not discard
  // the edits or default to resuming with the old requirements.
  await expect(page.locator('.studio-composer textarea')).toHaveValue('空队列指定默认值');
  await expect(page.getByRole('button', { name: '额度调整后继续' })).toHaveCount(0);
  await page.locator('.studio-composer textarea').clear();
  await expect(page.getByRole('button', { name: '额度调整后继续' })).toBeEnabled();
  expect(posts).toHaveLength(3);
  Object.assign(job, { action: 'validate', step: 'reconcile_repair_repair', status: 'failed', error_code: 'PROPOSAL_FORMAT' });
  await page.reload();
  await expect(page.getByText(/第 1 问还没有可执行用例/)).toBeVisible();
  await expect(page.getByText(/两次运行结果一致/)).toBeVisible();
  await page.getByRole('button', { name: '补齐用例并复验' }).click();
  await expect.poll(() => posts.length).toBe(4);
  expect(posts[3]).toMatchObject({ action: 'draft', revision: 3, confirm: true, auto_repair: true, require_checks: true });
  expect(posts[3]).not.toHaveProperty('resume_id');
  expect(posts[3]).not.toHaveProperty('question');
  Object.assign(job, { action: 'draft', step: 'draft_repair_repair', error_code: 'PROPOSAL_FORMAT' });
  await page.reload();
  await expect(page.getByRole('heading', { name: '起草未完成，方案已保存' })).toBeVisible();
  await expect(page.locator('.studio-composer textarea')).toHaveCount(0);
  await expect(resume).toBeEnabled();
  await page.getByRole('button', { name: '修改要求', exact: true }).click();
  await page.getByLabel('修改要求（可选）').fill('保留第 2 问');
  await expect(resume).toHaveCount(0);
  await expect(page.getByRole('button', { name: '更新要求并继续' })).toBeEnabled();
  await page.reload();
  await expect(page.getByLabel('修改要求（可选）')).toHaveValue('保留第 2 问');
  await page.getByLabel('修改要求（可选）').clear();
  await resume.click();
  await expect.poll(() => posts.length).toBe(5);
  expect(posts[4]).toMatchObject({ action: 'draft', revision: 3, resume_id: job.id });
  Object.assign(job, { action: 'validate', step: 'reconcile_repair', error_code: 'UNRESOLVED_CHECK' });
  await page.reload();
  await expect(page.getByRole('heading', { name: '独立复核未通过，草稿已保留' })).toBeVisible();
  await expect(page.getByText('查看有分歧的复核说明（未采信）')).toBeVisible();
  await page.getByRole('button', { name: '验证与审核' }).click();
  await expect(page.getByText('第 2 问 · 队列长度')).toBeVisible();
  await expect(page.locator('.studio-results dd')).toHaveText(['7', '9', '7', '7']);
  await expect(page.getByText(/复核未能解释分歧/)).toBeVisible();
  await expect(page.getByRole('button', { name: '确认试考并入库' })).toHaveCount(0);
  expect(posts).toHaveLength(5);
});

test('a failed validation can target one wrong question without rewriting a correct blind disagreement', async ({ page }) => {
  await setup(page);
  const id = 'author_' + 'e'.repeat(32);
  const item = { task_id: id, item_key: 'q1', title: '返回值', stage: 'draft', status: 'failed',
    kind: 'repository_understanding', revision: 7 };
  const issues = [{ question: 2, revise: true, message: '第 2 问的预期不符' },
    { question: 2, revise: true, message: '第 2 问的另一个检查也不符' },
    { question: 3, revise: false, message: '第 3 问的草稿预期与实测一致' }];
  const requests = [];
  await page.route('**/api/v1/admin/r2/authoring/' + id + '/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') {
      requests.push({ path, ...route.request().postDataJSON() });
      return route.fulfill({ status: 409, json: { detail: '测试拦截' } });
    }
    if (path.endsWith('/studio')) return route.fulfill({ json: { id, items: [item],
      usage: { requests: 0, input: 0, cached: 0, output: 0 }, active: null, sequence: 0 } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/drafts/q1')) return route.fulfill({ json: { ...item, history: [],
      content: { goal: '分析', conversation: [], proposal: { id: 'approved', phases: [] }, decision: { text: '修订' },
        scope: { repository: 'demo', version: '12345678', files: [], writable: [] },
        document: { questions: [1, 2, 3].map(n => ({ title: '小问 ' + n })) },
        preliminary: issues.length ? { verdict: '通过' } : undefined },
      repair_limit: issues.some(i => i.revise) ? 3 : 0,
      validation_issues: issues, feedback: issues.length ? '旧的报错' : undefined,
      job: issues.length ? { revision: 7, status: 'failed', action: 'validate', step: 'observe', error_code: 'DISAGREEMENT' } :
        { revision: 7, status: 'failed', action: 'draft', step: 'draft', error_code: 'MODEL_UNAVAILABLE' } } });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/admin/r2/authoring/' + id + '/studio?item=q1');
  const fix = page.getByRole('button', { name: '按原要求修订并复验' });
  await expect(fix).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('第 3 问的草稿预期与实测一致');
  await expect(page.getByRole('alert')).not.toContainText('旧的报错');
  const editor = page.locator('.studio-composer textarea');
  await expect(page.getByRole('combobox', { name: '修订范围' })).toHaveValue('2');
  await editor.fill('第二问改为负数输入');
  await expect(fix).toHaveCount(0);
  expect(requests).toHaveLength(0);
  await page.getByRole('button', { name: '按新要求修订并复验' }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({ revision: 7, question: 2, action: 'draft', decision_id: 'approved',
    confirm: true, auto_repair: true, message: '第二问改为负数输入',
    path: '/api/v1/admin/r2/authoring/' + id + '/drafts/q1/decisions/approved/answer' });
  await expect(editor).toHaveValue('第二问改为负数输入');
  await page.reload();
  await expect(editor).toHaveValue('第二问改为负数输入');
  await expect(fix).toHaveCount(0);
  await editor.clear();
  await fix.click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1]).toMatchObject({ question: 2, auto_repair: true, action: 'draft', message: '' });
  issues.splice(0, 2);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await page.getByRole('button', { name: '重新独立核验' }).click();
  await expect(fix).toHaveCount(0);
  await expect.poll(() => requests.length).toBe(3);
  expect(requests[2]).toMatchObject({ revision: 7, action: 'validate' });
  expect(requests[2].auto_repair).toBeUndefined();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  issues.splice(0);
  await page.reload();
  await expect(page.getByRole('button', { name: '按要求修订' })).toBeDisabled();
  await page.getByRole('combobox', { name: '修订范围' }).selectOption('2');
  const resume = page.getByRole('button', { name: '继续修订第 2 问' });
  await expect(resume).toBeVisible();
  await editor.fill('使用本轮新要求');
  await expect(resume).toHaveCount(0);
  await editor.clear();
  await resume.click();
  await expect.poll(() => requests.length).toBe(4);
  expect(requests[3]).toMatchObject({ revision: 7, action: 'draft', question: 2, confirm: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test('examiner navigation and long labels fit all themes and narrow screens', async ({ page }) => {
  await setup(page);
  await page.goto('/admin/r2');
  await expect(page.getByRole('heading', { name: '命题任务' })).toBeVisible();
  for (const theme of ['cool', 'warm', 'graphite']) {
    await page.getByRole('button', { name: '设置' }).click();
    await page.getByLabel('界面主题').selectOption(theme);
    await page.getByLabel('字体大小').selectOption('largest');
    await page.keyboard.press('Escape');
    for (const width of [1440, 950, 790, 390, 360]) {
      await page.setViewportSize({ width, height: 860 });
      const clipped = await page.evaluate(() => [
        document.documentElement, ...document.querySelectorAll('.home-block, .examiner-nav, .home-metric, .home-actions, .home-tool'),
      ].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.className));
      expect(clipped, theme + ' ' + width).toEqual([]);
    }
  }
});

test('a runnable reading plan can require checks for static topics without rewriting the discussion', async ({ page }) => {
  await setup(page);
  const id = 'author_' + '6'.repeat(32);
  const item = { task_id: id, item_key: 'q1', title: '库存调整', kind: 'repository_understanding',
    status: 'waiting', stage: 'waiting', revision: 2, digest: 'plan-before-draft', automatic: true,
    history: [], discussions: [], content: { goal: '用日常操作考查新同学', conversation: [],
      scope: { repository: 'org/repo', version: '72664730', files: ['shop.py'], writable: [] },
      proposal: { id: 'first-plan', title: '库存调整', summary: '按一次调用说明结果。',
        suggestion: '结合 `shop.py` 的实现给出一次具体应用。', audience: '入职同学', difficulty: '入门',
        outline: ['读取 `x`', '新增条目', '覆盖已有条目', '删除条目', '查询缺失值'],
        check_questions: [1, 3, 4, 5], static: { 2: '只读源码' }, phases: [] },
    } };
  const posts = [];
  await page.route('**/api/v1/admin/r2/authoring/' + id + '/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') {
      posts.push(route.request().postDataJSON());
      return route.fulfill({ status: 409, json: { detail: '模拟冲突' } });
    }
    if (path.endsWith('/studio')) return route.fulfill({ json: { id, items: [item],
      usage: { requests: 2, input: 400, cached: 10, output: 250 }, active: null, sequence: 0 } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/drafts/q1')) return route.fulfill({ json: item });
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/admin/r2/authoring/' + id + '/studio?item=q1');
  const button = name => page.getByRole('button', { name, exact: true });
  await expect(page.locator('.studio-proposal code')).toHaveText('shop.py');
  await expect(page.locator('.studio-plan code')).toHaveText('x');
  await expect(page.locator('.studio-materials')).not.toContainText('具体应用');
  await expect(page.locator('.studio-plan')).toContainText('源码审阅');
  await page.getByRole('checkbox', { name: /第 2 问也用固定源码实测/ }).check();
  await expect(page.locator('.studio-plan small')).toHaveText(Array(5).fill('固定源码实测'));
  await page.setViewportSize({ width: 390, height: 844 });
  const editor = page.getByRole('textbox', { name: '补充要求（可选）' });
  await editor.fill('保留每问一次调用');
  await button('方案与源码').click();
  await expect(page.locator('.studio-talk')).not.toBeVisible();
  await expect(page.locator('.studio-plan')).toBeVisible();
  await button('命题对话').click();
  await expect(editor).toHaveValue('保留每问一次调用');
  expect(posts).toHaveLength(0);
  await button('确认并按新要求命题').click();
  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({ action: 'draft', require_checks: true, auto_repair: true, confirm: true, decision_id: 'first-plan' });
  expect(posts[0].message).toBe('保留每问一次调用');
  await button('先重新讨论方案').click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1]).toMatchObject({ action: 'plan', require_checks: true, message: '保留每问一次调用' });
  await editor.clear();
  await button('确认方案并自动命题').click();
  await expect.poll(() => posts.length).toBe(3);
  expect(posts[2]).toMatchObject({ action: 'draft', require_checks: true });
  expect(posts[2].message || '').toBe('');
});

test('new studio keeps a certified version during discussion and scopes any accepted change', async ({ page }) => {
  await setup(page);
  const id = 'author_' + '7'.repeat(32);
  const replyId = 'job_' + '9'.repeat(32);
  const posts = [];
  const discussions = [];
  let active = null;
  const phase = { capabilities: [], minutes: 15 };
  const review = { verdict: '通过', fields: ['C1'], refs: ['s1'], issues: [], conclusion: '已对照源码' };
  const point = { key: 'x', points: 20, anchor: '取到 `value`', refs: ['s1'] };
  const questions = Array.from({ length: 5 }, (_, i) => ({
    id: 'part' + i, title: '题目' + i, body: '考生的问题' + i + ' `lookup("  a  ")`', reference: '依据 `source`' + i,
    marks: [point], checks: [],
  }));
  const item = { task_id: id, item_key: 'q1', title: '门店业务', kind: 'repository_understanding',
    status: 'review', stage: 'review', revision: 8, digest: 'draft', automatic: true, history: [],
    discussions, proof: { hash: 'validated', question_version_id: 'candidate', review,
      behavior: { mode: 'static', note: '模拟静态审核' }, image: 'image', release_hash: 'release' },
    content: { goal: '工作场景', conversation: [], decision: { text: '采用' }, preliminary: review,
      proposal: { id: 'plan', title: '提案', summary: '五问', suggestion: '聚焦取值',
        phases: [{ ...phase, title: '探索' }, { ...phase, title: '作答' }] },
      document: { questions, sources: { s1: { path: 'shop.py', start: 5, end: 9 } }, fields: {} },
      scope: { repository: 'test', version: '1234567890', files: ['shop.py'], writable: [] } },
    preview: { explore: [{ title: '探索', body: '先读 shop.py' }], answer: questions },
  };
  await page.route('**/api/v1/admin/r2/authoring/' + id + '/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'POST') {
      const post = route.request().postDataJSON();
      posts.push(post);
      if (post.action === 'discuss') {
        discussions.push({ id: replyId, revision: 8, current: true, status: 'done', mode: 'discuss',
          rubric: { question: 2, marks: [{ points: 20, anchor: '取到 `value`' }] },
          created_at: 1750000000, message: post.message, reply: {
            answer: '根据 `shop.py` 分析。', refs: ['s1'], change: '只改第二问', question: 2,
          } });
        return route.fulfill({ json: { ...post, id: replyId, item_key: 'q1', step: 'discuss' } });
      }
      return route.fulfill({ status: 409, json: { detail: '模拟其他页面已经改稿' } });
    }
    if (path.endsWith('/studio')) return route.fulfill({ json: { id, items: [item],
      usage: { requests: 5, input: 400, cached: 10, output: 250 }, active, sequence: 0,
      model_usage: [{ name: 'DeepSeek Flash', requests: 3, input: 220, output: 110 },
        { name: 'DeepSeek Pro', requests: 2, input: 180, output: 140, uncertain: 1 }],
    } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    if (path.endsWith('/drafts/q1')) return route.fulfill({ json: item });
    return route.fulfill({ status: 404, json: {} });
  });
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto('/admin/r2/authoring/' + id + '/studio?item=q1');
  await expect(button('交流')).toHaveAttribute('aria-pressed', 'true');
  const meter = page.locator('.studio-meter');
  const surface = page.locator('.studio-workspace');
  const originalY = (await surface.boundingBox()).y;
  const usage = meter.getByRole('region', { name: '命题用量明细' });
  await button('任务用量 · 5 次').click();
  await expect(usage).toBeVisible();
  expect((await surface.boundingBox()).y).toBe(originalY);
  const rect = await usage.boundingBox();
  const trigger = await button('任务用量 · 5 次').boundingBox();
  expect(rect.y).toBeGreaterThanOrEqual(trigger.y + trigger.height);
  expect(Math.abs(rect.x + rect.width - trigger.x - trigger.width)).toBeLessThan(2);
  const desktop = page.viewportSize();
  for (const viewport of [{ width: 390, height: 844 }, { width: 844, height: 390 }]) {
    await page.setViewportSize(viewport);
    const popover = await usage.boundingBox();
    expect(popover.x).toBeGreaterThanOrEqual(0);
    expect(popover.y).toBeGreaterThanOrEqual(0);
    expect(popover.x + popover.width).toBeLessThanOrEqual(viewport.width);
    expect(popover.y + popover.height).toBeLessThanOrEqual(viewport.height);
  }
  await page.setViewportSize(desktop);
  await expect(meter).toContainText('DeepSeek Pro · 2 次');
  await expect(meter).toContainText('1 次用量待核对');
  await expect(meter).toContainText('共输入 400 · 输出 250');
  await page.keyboard.press('Escape');
  await expect(usage).toBeHidden();
  await button('任务用量 · 5 次').click();
  await button('关闭用量明细').click();
  await expect(usage).toBeHidden();
  item.proof.verification = {
    models: { solve: 'reader', audit: 'auditor' }, reused: ['solve'],
    questions: Object.fromEntries(questions.map((q, i) => ['q' + (i + 1), {
      independent: { answer: '独立回答' + i, gap: '', evidence: { path: 'shop.py', start: 7, end: 7, quote: 'return text.lower()' } },
      ...(i === 1 && { dispute: { objections: ['怀疑选取了末项'], response: { basis: '索引为零', refs: ['s1'] } },
        resolution: '再次查阅实现，实际选中首项。' }),
      verdict: '一致', basis: '逐项结论' + i, reference: { r1: q.reference }, sample: { s1: '样例回答' + i },
      observations: {}, marks: { x: { points: 20, items: ['r1', 's1'], basis: '可核对的返回值', refs: ['s1'],
        conditions: [{ text: '可用等价说明', basis: '回答允许直接写下标', reference: '按位置给出说明' }] } },
    }])),
    contrast: { question: 'q2', anchor: '说明返回值如何得到', before: '取首项', equivalent: '取第一项', mistake: '取最后一项', basis: '检查顺序' },
  };
  item.proof.assignments = { q2: { demand: '写出第二次查询的结果', alignment: '输入顺序保持不变，需要考生独立推导选中了哪一项。' } };
  item.proof.review = { ...review, contrast: { basis: '下标零取首项' } };
  item.proof.trial_contrast = { criterion: 'q2.x', maximum: 20 };
  item.proof.trials = ['reference', 'equivalent', 'mistake'].map((sample, i) => ({
    sample, total: i === 2 ? 78 : 100, scores: { 'q2.x': i === 2 ? 0 : 20, 'q1.x': i === 2 ? 18 : 20 },
    objective: null, process: null, answers: i === 2 ? 78 : 100, locked: true,
  }));
  item.proof.behavior = {
    mode: 'observations', results: { checks: [{ key: 'slug', matches: true, actual: [{ value: 'hello_x' }] }] },
    predictions: { slug: [{ value: 'Hello_X' }] },
    execution: { slug: [{ step: 1, lines: { 'shop.py': [5, 6, 7] }, arguments: {},
      references: [[['#1', 'bins'], 1, 2], [['@', 'bins'], null, 2]] }] },
    transitions: { slug: [{ step: 1, call: 'shop.format', input: 'Hello-X', parameter: 'text',
      after_line: [[6, 'Hello_X']], changed_by: { 6: "word = word.replace('-', '_')" }, return_line: 7, returned: 'hello_x',
      substitutions: [{ line: 5, pattern: '_+', replacement: '_', changed: false }],
      table_entry: { line: 4, source: "('-', '_')", position: 2, total: 4 } }] },
    reconciliation: { slug: { basis: '最后整体转小写', citation: { path: 'shop.py', start: 5, end: 9, quote: 'return text.lower()' } } },
  };
  questions[0].checks = [{ key: 'slug', name: '转换', expected: [{ value: 'hello_x' }], steps: [] }];
  await page.reload();
  await button('验证与审核').click();
  const trace = page.locator('.studio-trace');
  await expect(trace.locator('summary')).toHaveText('查看调用过程 · 1 次');
  await trace.locator('summary').click();
  await expect(trace).toContainText("word = word.replace('-', '_')");
  await expect(trace).toContainText('执行后值不变');
  await expect(trace).toContainText('第 6 行后');
  await expect(trace).toContainText('Hello_X');
  await expect(trace).toContainText('第 7 行');
  await expect(trace).toContainText('表中第 2 项，共 4 项');
  await page.getByText('查看执行位置与参数变化', { exact: true }).click();
  await page.getByText('查看容器引用关系', { exact: true }).click();
  await expect(page.getByRole('rowheader', { name: '参数 1["bins"]' })).toBeVisible();
  await expect(page.getByText('对象 2（已替换）')).toBeVisible();
  await expect(page.getByText('L5 → L6 → L7')).toBeVisible();
  await expect(page.getByText('已核对 5 / 5 个评分点')).toBeVisible();
  await expect(page.getByText('题面如何落实考点')).toHaveCount(0);
  await page.getByRole('group', { name: '选择核对的小问' }).getByRole('button', { name: '第 2 问' }).click();
  await page.getByText('题面如何落实考点', { exact: true }).click();
  await expect(page.getByText('写出第二次查询的结果', { exact: true })).toBeVisible();
  await expect(page.getByText(item.proof.assignments.q2.alignment, { exact: true })).toBeVisible();
  await page.getByText('查看争议与独立复核依据', { exact: true }).click();
  for (const s of ['怀疑选取了末项', '索引为零', '再次查阅实现，实际选中首项。']) await expect(page.getByText(s, { exact: true })).toBeVisible();
  await page.getByText('只看考生材料的独立作答', { exact: true }).click();
  await expect(page.getByText('独立回答1', { exact: true })).toBeVisible();
  await page.locator('.studio-fact > summary').click();
  await expect(page.locator('.studio-fact > summary code')).toHaveText('value');
  await expect(page.getByText('样例回答1', { exact: true })).toBeVisible();
  await expect(page.getByText('回答允许直接写下标', { exact: true })).toBeVisible();
  await page.getByText('查看试考对照', { exact: true }).click();
  await expect(page.getByText('下标零取首项')).toBeVisible();
  await page.getByText('其他评分点也发生变化 · 1 处').click();
  await expect(page.getByText('第 1 问 · 评分点 1 · 易错回答从 20 分变为 18 分')).toBeVisible();
  await expect(page.getByText('取最后一项', { exact: true })).toBeVisible();
  await button('考生预览').click();
  await expect(trace).toHaveCount(0);
  await expect(page.getByText('回答允许直接写下标', { exact: true })).toHaveCount(0);
  await expect(page.getByText('取最后一项', { exact: true })).toHaveCount(0);
  await expect(page.getByText('下标零取首项')).toHaveCount(0);
  await expect(page.getByText(/其他评分点也发生变化/)).toHaveCount(0);
  await expect(page.getByText('独立回答1', { exact: true })).toHaveCount(0);
  await expect(page.getByText('怀疑选取了末项', { exact: true })).toHaveCount(0);
  await expect(page.locator('.studio-materials')).toContainText('考生的问题1');
  await button('阶段二 · 作答').click();
  await button('第 2 问').click();
  await expect(page.locator('.studio-materials')).toContainText('考生的问题1');
  expect(await page.locator('.studio-materials article code').first().innerText()).toBe('lookup("  a  ")');
  await page.getByRole('textbox', { name: '给命题 Agent 的消息' }).fill('只修改第二问的评分标准');
  await button('发送').click();
  const apply = button('仅修改第 2 问并复验');
  await expect(apply).toBeVisible();
  await expect(page.locator('.studio-talk')).toHaveCount(1);
  await expect(page.locator('.studio-materials')).toContainText('考生的问题1');
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({ action: 'discuss', revision: 8, message: '只修改第二问的评分标准' });
  expect(posts[0]).not.toHaveProperty('confirm');
  const rubric = page.locator('.studio-rubric');
  await rubric.getByText('核对第 2 问评分原文 · 第 8 版').click();
  await expect(rubric.getByText('20 分')).toBeVisible();
  await expect(rubric.locator('code')).toHaveText('value');
  await expect(page.locator('.studio-materials')).not.toContainText('取到');
  await rubric.locator('summary').click();
  await button('私有评分').click();
  await expect(page.locator('.studio-mark code').first()).toHaveText('value');
  await expect(page.locator('.studio-materials details[open] > summary').first()).toContainText('题目1');
  const unsent = page.getByRole('textbox', { name: '给命题 Agent 的消息' });
  await unsent.fill('我还需要核对评分点');
  await button('试考与入库').click();
  await expect(unsent).toBeHidden();
  await expect(button('确认试考并入库')).toBeDisabled();
  await page.getByRole('checkbox').check();
  await expect(button('确认试考并入库')).toBeEnabled();
  await button('返回交流').click();
  await expect(unsent).toHaveValue('我还需要核对评分点');
  await expect(apply).toBeVisible();
  await page.reload();
  await expect(apply).toBeVisible();
  await expect(unsent).toHaveValue('我还需要核对评分点');
  expect(posts).toHaveLength(1);
  await expect(button('私有评分')).toHaveAttribute('aria-pressed', 'true');
  await button('考生预览').click();
  await expect(page.locator('.studio-materials')).toContainText('考生的问题1');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(button('试考与入库')).toBeVisible();
  await button('题目材料').click();
  await expect(page.locator('.studio-markdown').filter({ hasText: '考生的问题1' })).toBeVisible();
  await button('命题对话').click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await apply.click();
  await expect.poll(() => posts.length).toBe(2);
  expect(posts[1]).toMatchObject({ revision: 8, action: 'draft', decision_id: 'plan', discussion_id: replyId,
    confirm: true, auto_repair: true, question: 2 });
  await expect(page.getByRole('alert')).toBeVisible();
  expect(posts[1]).not.toHaveProperty('message');
  await button('直接修改').click();
  await page.getByRole('textbox', { name: '修改要求' }).fill('第 2 问只改评分规则');
  await expect(page.getByRole('combobox', { name: '修订范围' })).toHaveValue('2');
  await expect(button('修改第 2 问并复验')).toBeEnabled();
  await page.getByRole('combobox', { name: '修订范围' }).selectOption('3');
  await page.reload();
  await expect(button('直接修改')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('combobox', { name: '修订范围' })).toHaveValue('3');
  await expect(page.getByRole('textbox', { name: '修改要求' })).toHaveValue('第 2 问只改评分规则');
  await expect(page.getByText('文字要求只改第 2 问，请核对修订范围。')).toBeVisible();
  await expect(button('修改第 3 问并复验')).toBeDisabled();
  await page.getByRole('textbox', { name: '修改要求' }).fill('改成按门店查询');
  await button('修改第 3 问并复验').click();
  await expect.poll(() => posts.length).toBe(3);
  expect(posts[2]).toMatchObject({ revision: 8, action: 'draft', question: 3, auto_repair: true, message: '改成按门店查询' });
  await button('讨论新方案').click();
  await button('生成备选方案').click();
  await expect.poll(() => posts.length).toBe(4);
  expect(posts[3]).toMatchObject({ action: 'plan', revision: 8 });
  expect(posts[3]).not.toHaveProperty('confirm');
  item.stage = 'draft';
  item.status = 'draft';
  delete item.proof;
  item.repair_limit = 3;
  item.job = { id: 'failed', action: 'validate', status: 'failed', revision: 8,
    step: 'explanation', error_code: 'MATERIALS' };
  item.explanation_issues = [{ question: 2, message: '第 2 问参考答案中的返回值和中间态写反' }];
  discussions.length = 0;
  await page.reload();
  await expect(button('交流')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('heading', { name: '第 2 问需要修正' })).toBeVisible();
  await expect(page.getByText('原因编号 MATERIALS')).toHaveCount(0);
  await expect(button('按原要求修订并复验')).toBeVisible();
  await page.getByText('查看逐问依据').click();
  await expect(page.getByText(/返回值和中间态写反/)).toBeVisible();
  item.job = { id: 'audit-format', action: 'validate', status: 'failed', revision: 8,
    step: 'audit2_repair', error_code: 'PROPOSAL_FORMAT', can_resume: true };
  delete item.explanation_issues;
  await page.reload();
  await expect(page.getByText(/核验记录不完整/)).toBeVisible();
  await expect(button('按原要求继续')).toHaveCount(1);
  item.job = { id: 'invalid-example', action: 'draft', status: 'failed', revision: 8,
    step: 'probe', error_code: 'PROPOSAL_FORMAT', can_resume: true };
  const priorFeedback = item.feedback;
  item.feedback = 'q2：用例 1 不支持动态定义或延迟执行';
  await page.reload();
  await expect(page.getByText(/第 2 问的验证用例使用了/)).toBeVisible();
  await expect(button('按原要求继续')).toHaveCount(1);
  item.feedback = priorFeedback;
  item.job = { id: 'incomplete', action: 'draft', status: 'failed', revision: 8,
    step: 'draft_repair', error_code: 'PROPOSAL_FORMAT', can_resume: true };
  await page.reload();
  await expect(page.getByRole('heading', { name: '修订未完成，上一版草稿已保留' })).toBeVisible();
  await expect(button('按原要求继续')).toHaveCount(1);
  await expect(button('交流')).toBeVisible();
  await button('按原要求继续').click();
  await expect.poll(() => posts.length).toBe(5);
  expect(posts[4]).toMatchObject({ action: 'draft', revision: 8, resume_id: 'incomplete' });
  active = { id: 'job-validating', status: 'queued', action: 'validate', step: 'queued',
    revision: 8, item_key: 'q1', repair_cycle: 2, repair_limit: 3 };
  await page.reload();
  await expect(page.locator('.studio-live').getByRole('status')).toContainText('排队等待验证');
  active = { ...active, status: 'running', step: 'audit2_repair', limit_question: 2,
    created_at: Math.floor(Date.now() / 1000) - 70, usage: { requests: 4 },
    progress: { review_questions: '3、4' } };
  await page.reload();
  await expect(page.locator('.studio-elapsed')).toHaveText(/本次验证与审核已用 1 分 .*已发出 4 次模型请求/);
  await expect(page.locator('.studio-live').getByRole('status')).toContainText('第 2 问已修改，正在复验整题');
  await expect(page.locator('.studio-live [aria-current="step"]')).toContainText('补充核对 · 第 3、4 问');
  active = { ...active, repair_cycle: 0, limit_question: undefined };
  await page.reload();
  await expect(page.locator('.studio-live').getByRole('status')).toContainText('正在核验当前版本');
  await expect(page.locator('.studio-live .studio-progress li')).toHaveCount(3);
  await expect(page.locator('.studio-live [data-state="done"]')).toHaveText(/验证源码与答案/);
  active = { id: 'job-release', status: 'running', action: 'release', step: 'grading', revision: 8,
    item_key: 'q1', progress: { sample: 'partial' } };
  await page.reload();
  const live = page.locator('.studio-live');
  await expect(live.getByRole('status')).toContainText('部分答案');
  await expect(live.locator('[aria-current="step"]')).toContainText('部分答案试考');
  await expect(live.locator('[data-state="done"]')).toContainText('参考答案试考');
  await expect(live.getByRole('button', { name: '暂停' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  active = null;
  Object.assign(item, { job: null, proof: undefined, status: 'blocked', stage: 'blocked',
    repair_limit: 3, pending_review: { revision: 7, issues: ['核实第二项评分依据'] } });
  item.content.preliminary = item.content.advice = { verdict: '需核实', issues: ['早先的提纲存在不同示例'] };
  await page.reload();
  await expect(page.getByText(/第 7 版的审核意见已保留/)).toBeVisible();
  await expect(button('按原要求修订并复验')).toBeVisible();
  await expect(button('保留草稿重新验证')).toHaveCount(0);
  await page.getByText('查看审核意见', { exact: true }).click();
  await expect(page.getByText('核实第二项评分依据', { exact: true })).toBeVisible();
  Object.assign(item, { pending_review: undefined, review_scope: [1, 3],
    proof: { hash: 'new-report', behavior: { mode: 'static', note: '静态审核' },
      review: { ...review, verdict: '需核实', issues: ['引用缺失'] } } });
  item.content.advice = undefined;
  item.content.preliminary = review;
  await page.reload();
  await expect(button('按原要求修订并复验')).toHaveCount(0);
  await expect(page.getByText(/超出了上次允许修改的范围/)).toBeVisible();
  const extend = button('允许修订第 1、3 问并复验');
  await expect(extend).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await extend.click();
  await expect.poll(() => posts.at(-1)).toMatchObject({ action: 'draft', review_scope: [1, 3],
    proof_hash: 'new-report', confirm: true, auto_repair: true });
});
