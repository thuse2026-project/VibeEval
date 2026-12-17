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
  await page.getByRole('radio', { name: /代码审阅/ }).check();
  await goal.fill('检查会议时间段是否有重叠');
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
