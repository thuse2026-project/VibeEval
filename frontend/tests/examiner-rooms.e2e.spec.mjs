import { expect, test } from '@playwright/test';

const meta = { current_template: null, can_create_paper: true };
const room = name => ({
  id: 'room_' + name, candidate_name: name, exam_title: '自选卷', exam_status: 'invited',
  admission_expires_at: 1900000000, token_available: true, stage_count: 2,
});

async function openRooms(page, handle) {
  await page.route('**/api/v1/admin/**', route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/me')) return route.fulfill({ json: {
      username: 'teacher', name: '考官', server_time: 1800000000, expires_at: 1800010800,
    } });
    return handle(route, url);
  });
  await page.goto('/admin/r2/rooms');
}

test('room actions align across statuses and remain accessible on a narrow screen', async ({ page }) => {
  const items = [room('待入场的考生'), { ...room('已交卷的考生'), exam_status: 'completed', token_available: false,
    grading: { graded: 2, total: 2, published: true, needs_review: false, review_submission_id: null } }];
  await page.setViewportSize({ width: 1280, height: 800 });
  await openRooms(page, route => route.fulfill({ json: { meta, items, next_cursor: null } }));
  const actions = page.getByRole('group', { name: '考试管理' });
  const buttons = [actions.getByRole('link', { name: '题库' }), actions.getByRole('button', { name: '自选组卷' }), actions.getByRole('button', { name: '创建房间' })];
  for (const button of buttons) await expect(button).toBeVisible();
  const boxes = await Promise.all(buttons.map(button => button.boundingBox()));
  expect(boxes.map(box => [box.y, box.width, box.height])).toEqual(Array(3).fill([boxes[0].y, boxes[0].width, boxes[0].height]));
  const rows = page.getByRole('table', { name: '考试房间列表' }).locator('tbody tr');
  expect((await rows.nth(1).boundingBox()).height).toBe((await rows.first().boundingBox()).height);
  await page.setViewportSize({ width: 390, height: 844 });
  for (const target of [...buttons, rows.first().getByRole('button'), rows.nth(1).getByRole('button')]) {
    const box = await target.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(390);
  }
  await rows.first().getByText('待入场的考生').scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

for (const late of ['page', 'error', 'credential']) {
  test(`changing room search discards the previous pending ${late}`, async ({ page }) => {
    let pending;
    await openRooms(page, (route, url) => {
      if (url.searchParams.has('cursor') || url.pathname.endsWith('/token')) {
        pending = route;
        return;
      }
      const filtered = url.searchParams.get('q') === '新考生';
      return route.fulfill({ json: {
        items: [room(filtered ? '新考生' : '原考生')], meta, next_cursor: filtered ? null : 'first',
      } });
    });
    const action = late === 'credential' ? '入场凭证' : '加载更多';
    await page.getByRole('button', { name: action }).click();
    await expect.poll(() => Boolean(pending)).toBe(true);
    await page.getByLabel('搜索考生').fill('新考生');
    await expect(page.getByRole('cell', { name: '新考生' })).toBeVisible();
    if (late === 'error') await pending.fulfill({ status: 409, json: { detail: '旧页错误' } });
    if (late === 'page') await pending.fulfill({ json: { items: [room('旧分页')], meta, next_cursor: null } });
    if (late === 'credential') await pending.fulfill({ json: { token: 'obsolete-token', entry_url: '/entry' } });
    await expect(page.getByRole('button', { name: '入场凭证' })).toBeEnabled();
    await expect(page.getByRole('cell', { name: '新考生' })).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('cell', { name: '旧分页' })).toHaveCount(0);
    if (late === 'credential') {
      await page.getByLabel('搜索考生').fill('');
      await expect(page.getByRole('cell', { name: '原考生' })).toBeVisible();
      await expect(page.getByText('obsolete-token')).toHaveCount(0);
    }
  });
}

test('retrying a failed room search keeps its name and status filters', async ({ page }) => {
  const queries = [];
  await openRooms(page, (route, url) => {
    if (url.searchParams.get('q') === '林' && url.searchParams.get('status') === 'completed') {
      queries.push(url.search);
      if (queries.length === 1) return route.fulfill({ status: 503, json: { detail: '数据库暂不可用' } });
      return route.fulfill({ json: { items: [{ ...room('林同学'), exam_status: 'completed' }], meta, next_cursor: null } });
    }
    return route.fulfill({ json: { items: [], meta, next_cursor: null } });
  });
  await page.getByLabel('搜索考生').fill('林');
  await page.getByLabel('考试状态').selectOption('completed');
  await expect(page.getByRole('alert')).toHaveText('数据库暂不可用');
  await page.getByRole('button', { name: '重新读取房间' }).click();
  await expect(page.getByRole('cell', { name: '林同学' })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(queries).toHaveLength(2);
  expect(queries[1]).toBe(queries[0]);
});

test('room retry preserves the ordered paper and creation request after a resource conflict', async ({ page }) => {
  const attempts = [];
  const questions = ['A', 'B'].map(title => ({ title, question_version_id: 'version-' + title,
    repository_id: 'repo', source_commit: 'c'.repeat(40), kind: 'code_review', import_status: 'ready' }));
  const created = room('测试考生');
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: questions } });
    if (route.request().method() === 'POST') {
      attempts.push(route.request().postDataJSON());
      if (attempts.length === 1) return route.fulfill({ status: 409, json: { detail: '第 2 题的沙箱镜像或运行环境暂不可用' } });
      return route.fulfill({ json: { room: created, token: 'fixture-room-token', entry_url: '/entry' } });
    }
    return route.fulfill({ json: { items: attempts.length === 2 ? [created] : [], next_cursor: null, meta } });
  });
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByLabel('仓库范围').selectOption('true');
  for (const title of ['A', 'B']) await page.getByRole('button', { name: '添加 ' + title }).click();
  await page.getByRole('button', { name: '上移 B' }).click();
  await page.getByLabel('考生姓名').fill(created.candidate_name);
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  await page.getByLabel('入场截止（本地时间）').fill(tomorrow + 'T12:00');
  const create = page.getByRole('button', { name: '生成凭证' });
  await create.click();
  await expect(page.getByRole('alert')).toContainText('第 2 题');
  const draftUrl = page.url();
  expect(new URL(draftUrl).searchParams.get('draft')).toBeTruthy();
  await page.reload();
  await expect(page.getByLabel('考生姓名')).toHaveValue(created.candidate_name);
  await expect(page.getByLabel('入场截止（本地时间）')).toHaveValue(tomorrow + 'T12:00');
  await expect(page.getByLabel('仓库范围')).toHaveValue('true');
  await expect(page.getByLabel('本场题序').getByRole('listitem').first()).toContainText('version-B');
  await create.click();
  await expect(page.getByText('fixture-room-token')).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[0].request_key).toBeTruthy();
  expect(attempts[1]).toEqual(attempts[0]);
  expect(attempts[1].paper.items.map(item => item.question_version_id)).toEqual(['version-B', 'version-A']);
  await page.goto(draftUrl);
  await expect(page.getByText('当前标签页没有这份组卷草稿，可以重新创建房间。')).toBeVisible();
  await page.getByRole('button', { name: '创建房间' }).click();
  await expect(page).toHaveURL(/draft=/);
  await expect(page).not.toHaveURL(draftUrl);
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(0);
});

test('switching from fixed to custom restores the draft across bank navigation and clears it on cancel', async ({ page }) => {
  const q = { title: '审阅题', question_version_id: 'review-v1', kind: 'code_review',
    repository_id: 'repo', source_commit: 'c'.repeat(40), import_status: 'ready' };
  await openRooms(page, (route, url) => route.fulfill({ json: url.pathname.endsWith('/questions')
    ? { items: [q] } : { items: [], next_cursor: null, meta: { ...meta, current_template: { title: '固定卷', can_create: true, version: 'v1' } } } }));
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByRole('combobox', { name: '试卷', exact: true }).selectOption('custom');
  await page.getByRole('button', { name: '我的题库', exact: true }).click();
  await page.getByRole('button', { name: '添加 审阅题' }).click();
  await page.getByLabel('考生姓名').fill('草稿考生');
  await expect(page).toHaveURL(/draft=.+scope=mine/);
  const url = page.url();
  await page.getByRole('button', { name: '题库', exact: true }).click();
  await page.getByRole('link', { name: '返回当前组卷' }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('草稿考生');
  await expect(page.getByRole('button', { name: '我的题库', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(1);
  await page.getByRole('button', { name: '取消' }).click();
  await page.goto(url);
  await expect(page.getByRole('form', { name: '创建考试房间' })).toHaveCount(0);
  await expect(page.getByText('当前标签页没有这份组卷草稿，可以重新创建房间。')).toBeVisible();
});

test('refreshing a room result reopens the selected receipt even for identically named stages', async ({ page }) => {
  const stages = ['A', 'B'].map(id => ({ id, title: '同名审阅题', receipt: { id: 'receipt-' + id }, decision: null }));
  await openRooms(page, (route, url) => {
    const key = url.pathname.split('/').pop();
    if (key === 'rooms') return route.fulfill({ json: { items: [], meta, next_cursor: null } });
    if (key === 'sample') return route.fulfill({ json: { ...room('考生'), exam_status: 'completed', stages } });
    return route.fulfill({ json: { title: '同名审阅题', receipt: { id: 'receipt-' + key, kind: 'text' },
      submission: { phases: [], summary: { value: '提交说明 ' + key } }, grading: { state: 'four_stage' }, decision: null } });
  });
  await page.goto('/admin/r2/rooms/sample');
  await expect(page.getByText('提交说明：提交说明 A')).toBeVisible();
  await page.getByRole('button', { name: /2\. 同名审阅题/ }).click();
  await expect(page.getByText('提交说明：提交说明 B')).toBeVisible();
  await expect(page).toHaveURL(/submission=receipt-B$/);
  await page.reload();
  await expect(page.getByRole('button', { name: /2\. 同名审阅题/ })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByText('提交说明：提交说明 B')).toBeVisible();
  await expect(page.getByText('提交说明：提交说明 A')).toHaveCount(0);
});
