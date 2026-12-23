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

test('home, independent bank, draft recovery and separate grading queue', async ({ page }) => {
  const q = { question_id: 'column', question_version_id: 'version-one', title: '列统计', kind: 'feature_extension',
    repository_id: 'datasette', source_commit: 'a'.repeat(40), import_status: 'ready' };
  const done = { ...room('甲'), id: 'completed-room', exam_status: 'completed', token_available: false,
    grading: { graded: 1, total: 1, published: false, needs_review: true, review_submission_id: null },
    stages: [{ id: 'item-1', title: q.title, receipt: { id: 'receipt' }, decision: null }] };
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: [q] } });
    if (url.pathname.endsWith('/version-one')) return route.fulfill({ json: { ...q,
      resources: { files: 8, writable: ['app.py'], answers: 20, process: 10, objective: 70 },
      questions: [{ title: q.title, body: '实现列统计功能' }] } });
    if (url.pathname.endsWith('/completed-room')) return route.fulfill({ json: done });
    if (url.pathname.endsWith('/item-1')) return route.fulfill({ json: { title: q.title,
      receipt: { id: 'receipt', kind: 'text' }, submission: { phases: [] }, grading: { state: 'four_stage' }, decision: null } });
    return route.fulfill({ json: { items: url.searchParams.get('status') === 'completed' ? [done] : [],
      next_cursor: null, meta } });
  });
  await page.goto('/admin/r2');
  const nav = page.getByRole('navigation', { name: '考官导航' });
  const entrances = page.getByRole('navigation', { name: '工作台入口' });
  await expect(nav.getByRole('link', { name: '首页' })).toHaveAttribute('aria-current', 'page');
  await expect(entrances.getByRole('link', { name: /^出题/ })).toHaveAttribute('href', '/admin/r2/authoring');
  await expect(entrances.getByRole('link', { name: '考试房间' })).toHaveAttribute('href', '/admin/r2/rooms');
  await page.setViewportSize({ width: 375, height: 812 });
  await nav.getByRole('link', { name: '题库' }).click();
  await page.getByRole('button', { name: '题目版本 列统计' }).click();
  await expect(page.getByLabel('代码与评分')).toContainText('客观测试 70 分');
  await page.getByText('代码范围', { exact: false }).click();
  await expect(page.getByText('app.py')).toBeVisible();
  await page.getByRole('button', { name: '用此题组卷 列统计' }).click();
  await expect(page.getByLabel('本场题序')).toContainText('列统计');
  await page.getByLabel('考生姓名').fill('甲');
  await nav.getByText('首页').click();
  await page.getByRole('link', { name: /继续编辑组卷草稿/ }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('甲');
  await nav.getByRole('link', { name: '考试房间' }).click();
  await page.getByRole('link', { name: '阅卷', exact: true }).click();
  await page.getByRole('button', { name: '阅卷', exact: true }).click();
  await expect(page.getByText('查看逐题评定')).toBeVisible();
  await page.getByRole('link', { name: /返回阅卷列表/ }).click();
  await expect(page.getByRole('heading', { name: '阅卷' })).toBeVisible();
  await expect(page.getByRole('button', { name: '阅卷', exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375);
});

test('room actions align across statuses and remain accessible on a narrow screen', async ({ page }) => {
  const items = [room('待入场的考生'), { ...room('已交卷的考生'), exam_status: 'completed', token_available: false,
    grading: { graded: 2, total: 2, published: true, needs_review: false, review_submission_id: null } }];
  await page.setViewportSize({ width: 1280, height: 800 });
  await openRooms(page, route => route.fulfill({ json: { meta, items, next_cursor: null } }));
  const actions = page.getByRole('group', { name: '考试管理' });
  const buttons = [actions.getByRole('link', { name: '阅卷' }), actions.getByRole('button', { name: '创建房间' })];
  for (const button of buttons) await expect(button).toBeVisible();
  const boxes = await Promise.all(buttons.map(button => button.boundingBox()));
  expect(boxes[0].y).toBeCloseTo(boxes[1].y, 0);
  const rows = page.getByRole('list', { name: '考试房间列表' }).getByRole('listitem');
  await expect(rows).toHaveCount(2);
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
    await expect(page.getByRole('heading', { name: '新考生' })).toBeVisible();
    if (late === 'error') await pending.fulfill({ status: 409, json: { detail: '旧页错误' } });
    if (late === 'page') await pending.fulfill({ json: { items: [room('旧分页')], meta, next_cursor: null } });
    if (late === 'credential') await pending.fulfill({ json: { token: 'obsolete-token', entry_url: '/entry' } });
    await expect(page.getByRole('button', { name: '入场凭证' })).toBeEnabled();
    await expect(page.getByRole('heading', { name: '新考生' })).toBeVisible();
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('heading', { name: '旧分页' })).toHaveCount(0);
    if (late === 'credential') {
      await page.getByLabel('搜索考生').fill('');
      await expect(page.getByRole('heading', { name: '原考生' })).toBeVisible();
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
  await expect(page.getByRole('heading', { name: '林同学' })).toBeVisible();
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
  await page.getByRole('button', { name: '从题库选题', exact: true }).click();
  await page.getByRole('link', { name: '返回当前组卷' }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('草稿考生');
  await expect(page.getByRole('button', { name: '我的题库', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(1);
  await page.goto('/admin/r2/questions?scope=public&draft=missing');
  await page.getByRole('button', { name: '我的题库', exact: true }).click();
  await expect(page).toHaveURL(/scope=mine&draft=missing/);
  const nav = page.getByRole('navigation', { name: '考官导航' });
  await expect(nav.getByRole('link', { name: '题库' })).toHaveAttribute('href', /draft=missing/);
  await expect(nav.getByRole('link', { name: /组卷草稿/ })).toHaveCount(0);
  await expect(nav.getByRole('link', { name: '出题' })).toHaveAttribute('href', /draft%3Dmissing/);
  await expect(page.getByText(/当前标签页没有这份组卷草稿/)).toBeVisible();
  await expect(page.getByRole('button', { name: '题目版本 审阅题' })).toBeVisible();
  await expect(page.getByRole('button', { name: /加入当前试卷/ })).toHaveCount(0);
  const author = page.locator('.bank-page').getByRole('link', { name: '出题' });
  expect(new URL(await author.getAttribute('href'), page.url()).searchParams.get('return_to'))
    .toBe('/admin/r2/questions?scope=mine&draft=missing');
  await page.goto(url);
  await expect(page.getByLabel('考生姓名')).toHaveValue('草稿考生');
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

test('creation waits for durable retry state and includes the displayed account', async ({ page }) => {
  const accounts = [];
  await openRooms(page, route => {
    if (route.request().method() === 'POST') {
      accounts.push(route.request().headers()['x-vibeeval-examiner']);
      return route.fulfill({ json: { room: room('甲'), token: 'fixture-once', entry_url: '/entry' } });
    }
    return route.fulfill({ json: { items: [], next_cursor: null, meta: { ...meta,
      current_template: { title: '固定卷', can_create: true, version: 'v1' } } } });
  });
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByRole('combobox', { name: '试卷', exact: true }).selectOption('fixed');
  await page.getByLabel('考生姓名').fill('甲');
  await page.getByLabel(/入场截止/).fill(new Date(Date.now() + 172800000).toISOString().slice(0, 16));
  await page.evaluate(() => {
    const save = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith('vibeeval:paper:') && JSON.parse(value).pendingCreation) throw new Error('quota');
      save.call(this, key, value);
    };
  });
  const create = page.getByRole('button', { name: '生成凭证' });
  await create.click();
  await expect(page.getByRole('alert')).toContainText('无法保存组卷草稿');
  expect(accounts).toEqual([]);
  await page.reload();
  await expect(page.getByLabel('考生姓名')).toHaveValue('甲');
  await create.click();
  await expect(page.getByText('fixture-once')).toBeVisible();
  expect(accounts).toEqual(['teacher']);
});

test('rechecking an interrupted creation after a template change sends the original request', async ({ page }) => {
  const attempts = [];
  const created = room('同一场');
  await openRooms(page, route => {
    if (route.request().method() === 'POST') {
      attempts.push(route.request().postDataJSON());
      if (attempts.length === 1) return route.abort('connectionfailed');
      return route.fulfill({ json: { room: created, token: 'fixture-recovered', entry_url: '/entry' } });
    }
    const template = { title: '固定卷', version: attempts.length ? 'replacement' : 'original', can_create: true };
    return route.fulfill({ json: { items: attempts.length === 2 ? [created] : [], next_cursor: null,
      meta: { ...meta, current_template: template } } });
  });
  const button = name => page.getByRole('button', { name, exact: true });
  await button('创建房间').click();
  await page.getByRole('combobox', { name: '试卷', exact: true }).selectOption('fixed');
  await page.getByLabel('考生姓名').fill(created.candidate_name);
  await page.getByLabel('入场截止（本地时间）').fill(new Date(Date.now() + 172800000).toISOString().slice(0, 16));
  const authorLink = page.getByRole('navigation', { name: '考官导航' }).getByText('出题');
  const destination = async () => new URL(await authorLink.getAttribute('href'), page.url()).searchParams.get('return_to');
  expect(await destination()).toBe('/admin/r2/questions?scope=mine');
  await button('生成凭证').click();
  await expect(page.getByText(/上次建房结果尚未确认/)).toBeVisible();
  await page.reload();
  expect(await destination()).toBe('/admin/r2/questions?scope=mine');
  await button('按原设置重试').click();
  await expect(page.getByText('fixture-recovered')).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[0].template_version).toBe('original');
  expect(attempts[1]).toEqual(attempts[0]);
  await expect(page.getByRole('listitem').filter({ hasText: created.candidate_name })).toHaveCount(1);
  expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain('fixture-recovered');
});

test('version preview verifies the selected item and keeps filters separate in bank and composer', async ({ page }) => {
  const question = { question_id: 'review', question_version_id: 'v1', title: '同名题', kind: 'code_review',
    import_status: 'ready', source_commit: 'd'.repeat(40), repository_id: 'tiny-test' };
  let stale = true;
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/versions/v1')) return route.fulfill({ json: {
      ...question, question_version_id: stale ? 'v-old' : 'v1',
      questions: [{ title: '公开任务', body: stale ? '错误版本不可显示' : '核对缓存失效' }],
    } });
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: [question] } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByRole('button', { name: '从题库选题' }).click();
  const button = name => page.getByRole('button', { name, exact: true });
  await page.getByLabel('搜索题目').fill('tiny-test');
  await page.getByLabel('准备状态').selectOption('ready');
  await button('题目版本 同名题').click();
  const select = button('加入当前试卷 同名题');
  await expect(button('查看全部状态')).toBeVisible();
  await expect(select).toHaveCount(0);
  await button('查看全部状态').click();
  await expect(page.getByRole('alert')).toContainText('准备状态已更新');
  await expect(select).toBeDisabled();
  await expect(page.getByText('错误版本不可显示')).toHaveCount(0);
  stale = false;
  await button('重试读取详情').click();
  await expect(page.getByText('核对缓存失效')).toBeVisible();
  await select.click();
  await page.getByRole('link', { name: /返回当前组卷/ }).click();
  await expect(page.getByLabel('搜索题目')).toHaveValue('');
  await page.getByLabel('搜索题目').fill('同名');
  await page.getByLabel('题型').selectOption('code_review');
  await button('从题库选题').click();
  await expect(page.getByLabel('搜索题目')).toHaveValue('tiny-test');
  await page.getByRole('link', { name: /返回当前组卷/ }).click();
  await expect(page.getByLabel('搜索题目')).toHaveValue('同名');
  await expect(page.getByLabel('题型')).toHaveValue('code_review');
  for (let i = 1; i < 16; i++) await button('添加 同名题').click();
  await expect(button('添加 同名题')).toBeDisabled();
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(16);
  await page.reload();
  await expect(button('添加 同名题')).toBeDisabled();
  await button('移除 同名题').last().click();
  await expect(button('添加 同名题')).toBeEnabled();
});

test('archive returns to the original page after switching identically named stages on the timeline', async ({ page }) => {
  const id = 'room_' + 'a'.repeat(32);
  const stages = ['one', 'two'].map(key => ({ id: key, title: '审阅', receipt: { id: 'receipt-' + key }, decision: null }));
  const row = { submission_id: 'receipt-one', title: '审阅', candidate_name: '考生甲', candidate_id: id,
    exam_title: '组卷', exam_id: id, definition: 'r2-custom-paper', submitted_at: 1800000000,
    stage_number: 1, stage_count: 2, close_reason: 'manual', published_score: 0 };
  await openRooms(page, (route, url) => {
    const key = url.pathname.split('/').pop();
    if (key === 'rooms') return route.fulfill({ json: { items: [], meta, next_cursor: null } });
    if (key === 'submissions') return route.fulfill({ json: { items: [row], total: 21, page_size: 20, page: 2 } });
    if (key === id) return route.fulfill({ json: { ...room('考生甲'), id, exam_status: 'completed', stages } });
    if (key === 'timeline') return route.fulfill({ json: { conversations: [], items: [], next_cursor: null } });
    return route.fulfill({ json: { title: '审阅', receipt: { id: 'receipt-' + key, kind: 'text' },
      submission: { phases: [] }, grading: { state: 'four_stage' }, decision: null } });
  });
  await page.goto('/admin/r2/submissions?page=2');
  await expect(page.getByText('0 分', { exact: true })).toBeVisible();
  await expect(page.getByText(/第 1 \/ 2 题/)).toBeVisible();
  await page.getByRole('button', { name: '查看成绩' }).click();
  await page.getByRole('button', { name: '作答过程' }).click();
  await page.getByRole('button', { name: /2\. 审阅/ }).click();
  await expect(page.getByRole('button', { name: '作答过程' })).toHaveAttribute('aria-pressed', 'true');
  const link = page.getByRole('link', { name: /查看逐题评定/ });
  await expect(link).toHaveAttribute('href', /four\/receipt-two\?.*tab=timeline/);
  await page.reload();
  await expect(page.getByRole('button', { name: '作答过程' })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('link', { name: /返回历史答卷/ }).click();
  await expect(page).toHaveURL(/submissions\?page=2$/);
});

test('a long paper retains the selected receipt and a published zero on narrow screens', async ({ page }) => {
  const title = '同名审阅题 · ' + '很长的题目名称'.repeat(10);
  const stages = Array.from({ length: 16 }, (_, i) => ({
    id: 's' + (i + 1), title, receipt: { id: 'receipt-' + (i + 1) }, decision: null,
  }));
  await page.setViewportSize({ width: 390, height: 844 });
  await openRooms(page, (route, url) => {
    const key = url.pathname.split('/').pop();
    if (key === 'rooms') return route.fulfill({ json: { items: [], meta, next_cursor: null } });
    if (key === 'sample') return route.fulfill({ json: {
      ...room('考生'), exam_status: 'completed', stages, stage_count: 16,
      grading: { published: true, published_total: 0, graded: 16, total: 16 },
    } });
    const number = key.slice(1);
    return route.fulfill({ json: { title, receipt: { id: 'receipt-' + number, kind: 'text' },
      submission: { phases: [], summary: { value: '题号 ' + number } }, grading: { state: 'four_stage', final: 0 }, decision: null } });
  });
  await page.goto('/admin/r2/rooms/sample');
  const picker = page.getByLabel('当前题目');
  const next = page.getByRole('button', { name: '下一题' });
  const prev = page.getByRole('button', { name: '上一题' });
  await expect(prev).toBeDisabled();
  await expect(page.getByText('整场成绩已发布 · 总分 0 分')).toBeVisible();
  await picker.selectOption('receipt-15');
  await next.click();
  await expect(next).toBeDisabled();
  await expect(page.getByText('提交说明：题号 16')).toBeVisible();
  await page.reload();
  await expect(picker).toHaveValue('receipt-16');
  await expect(page.getByRole('link', { name: '查看逐题评定' })).toHaveAttribute('href', /receipt-16\?/);
  await prev.click();
  await expect(page.getByText('提交说明：题号 15')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});

test('a fixed paper exposes original code and isolates slow Agent filters and failed diff pages', async ({ page }) => {
  const stages = [{ id: 'q3', title: '业务拓展', receipt: { id: 'receipt' }, decision: null }];
  const conversations = [{ id: 'one', title: '较慢的对话' }, { id: 'two', title: '后选的对话' }];
  let pending;
  let diffReads = 0;
  await openRooms(page, async (route, url) => {
    const key = url.pathname.split('/').pop();
    if (key === 'rooms') return route.fulfill({ json: { items: [], meta, next_cursor: null } });
    if (key === 'fixed') return route.fulfill({ json: { ...room('考生'), exam_status: 'completed', stages } });
    if (key === 'sealed-code') return route.fulfill({ json: {
      sha256: 'sealed', files: [{ path: 'README.md', content: '说明' }, { path: 'src/main.py', content: 'answer = 42\n' }],
    } });
    if (key === 'evidence') return route.fulfill({ json: { items: [], next_cursor: null } });
    if (key === 'timeline') {
      const selected = url.searchParams.get('conversation_id');
      const data = { conversations, next_cursor: null, items: selected ? [{
        id: selected, actor: 'agent', kind: 'file_edit', text: selected + ' 的记录', path: 'src/main.py',
        occurred_at: 1800000000, diff_id: 'diff2',
      }] : [] };
      if (selected === 'one') await new Promise(resolve => { pending = resolve; });
      return route.fulfill({ json: data });
    }
    if (key === 'diff2') {
      if (++diffReads === 2) return route.fulfill({ status: 503, json: { detail: '差异暂不可用' } });
      const more = url.searchParams.get('cursor') === '1';
      return route.fulfill({ json: { diff: more ? '第二段' : '第一段', truncated: false, next_cursor: more ? null : 1 } });
    }
    return route.fulfill({ json: { title: '业务拓展', receipt: { id: 'receipt', kind: 'code' },
      submission: { phases: [] }, grading: { state: 'four_stage' }, decision: null } });
  });
  await page.goto('/admin/r2/rooms/fixed');
  await page.getByRole('button', { name: '查看封存文件' }).click();
  await expect(page.getByLabel('查看冻结文件')).toHaveValue('src/main.py');
  await expect(page.getByText('answer = 42')).toBeVisible();
  await page.getByRole('button', { name: '作答过程' }).click();
  const filter = page.getByRole('combobox', { name: '对话', exact: true });
  await filter.selectOption('one');
  await expect.poll(() => !!pending).toBe(true);
  await filter.selectOption('two');
  await expect(page.getByText('two 的记录')).toBeVisible();
  const late = page.waitForResponse(response => response.url().endsWith('conversation_id=one'));
  pending();
  await late;
  await page.getByText('查看差异 · src/main.py').click();
  await page.getByRole('button', { name: '加载下一段差异' }).click();
  await page.getByRole('button', { name: '重新读取差异' }).click();
  await expect(page.getByText('第一段第二段')).toBeVisible();
  await expect(page.getByText('one 的记录')).toHaveCount(0);
  await expect(filter).toHaveValue('two');
});

test('an imported version is located without changing the draft or losing the previous filter', async ({ page }) => {
  const first = { question_id: 'library', question_version_id: 'old', title: '原先的题', kind: 'code_review',
    import_status: 'ready', source_commit: 'd'.repeat(40), repository_id: 'tiny-test' };
  const imported = { ...first, title: '新题', question_id: 'new', question_version_id: 'new-v2' };
  const task = { id: 'author_' + 'd'.repeat(32), created_at: 1800000000 };
  const records = [{ ...imported, task_id: task.id, item_key: 'item', selectable: true, status: 'imported' }];
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: {
      items: [first, { ...imported, question_version_id: 'new-v1' }, imported],
    } });
    if (url.pathname.endsWith('/versions/new-v2')) return route.fulfill({ json: {
      ...imported, questions: [{ title: '新题', body: '新导入的题面' }],
    } });
    if (url.pathname.endsWith('/authoring')) return route.fulfill({ json: { tasks: [task], questions: records } });
    if (url.pathname.endsWith('/' + task.id)) return route.fulfill({ json: { ...task, items: records } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  const btn = name => page.getByRole('button', { name, exact: true });
  await btn('创建房间').click();
  await btn('我的题库').click();
  await page.getByLabel('搜索题目').fill('原先');
  await btn('添加 原先的题').click();
  await page.getByLabel('考生姓名').fill('田雨');
  const url = new URL(page.url());
  await page.goto('/admin/r2/authoring?' + new URLSearchParams({ return_to: url.pathname + url.search }));
  await page.getByRole('button', { name: /入库记录/ }).click();
  await page.getByRole('link', { name: /新题/ }).click();
  await page.getByRole('link', { name: /返回入库记录/ }).click();
  await expect(page.getByRole('button', { name: /入库记录/ })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('link', { name: /新题/ }).click();
  await page.getByRole('link', { name: '在组卷中查看 新题' }).click();
  await expect(page.getByText('新导入的题面')).toBeVisible();
  await expect(btn('添加 新题 · 版本 new-v2')).toHaveCount(1);
  await expect(btn('添加 新题 · 版本 new-v1')).toHaveCount(0);
  await expect(page.getByLabel('考生姓名')).toHaveValue('田雨');
  const order = page.getByLabel('本场题序').getByRole('listitem');
  await expect(order).toHaveCount(1);
  await btn('添加 新题 · 版本 new-v2').click();
  await btn('恢复原筛选').click();
  await expect(page.getByLabel('搜索题目')).toHaveValue('原先');
  await expect(order).toHaveCount(2);
  await order.nth(1).locator('summary').click();
  await expect(order.nth(1)).toContainText('new-v2');
});

test('a permitted examiner can start a paper with the exact ready version from either personal bank view', async ({ page }) => {
  const item = { question_id: 'new', question_version_id: 'authq_selected', repository_id: 'r',
    import_status: 'ready', title: '刚入库的题', source_commit: 'e'.repeat(40), kind: 'repository_understanding' };
  let allowed = false;
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: [
      item, { ...item, title: '其他版本', question_version_id: 'authq_previous' },
    ] } });
    if (url.pathname.endsWith('/versions/authq_selected')) return route.fulfill({ json: {
      ...item, questions: [{ title: '问题', body: '本版题面' }],
    } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta: { ...meta, can_create_paper: allowed } } });
  });
  const bank = '/admin/r2/questions?scope=mine';
  const focused = bank + '&locate=authq_selected';
  const start = page.getByRole('button', { name: /用这道题组卷/ });
  await page.goto(focused);
  await expect(page.getByText('本版题面')).toBeVisible();
  await expect(start).toHaveCount(0);
  await page.goto(bank);
  await expect(page.getByText('其他版本')).toBeVisible();
  await expect(start).toHaveCount(0);
  allowed = true;
  await page.reload();
  await expect(start).toHaveCount(2);
  await page.getByRole('button', { name: /用这道题组卷 其他版本/ }).click();
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(1);
  await expect(page.getByLabel('本场题序')).toContainText('其他版本');
  await page.goto(focused);
  await expect(start).toHaveCount(1);
  await start.click();
  await expect(page.getByRole('form', { name: '创建考试房间' })).toBeVisible();
  const order = page.getByLabel('本场题序').getByRole('listitem');
  await expect(order).toHaveCount(1);
  await order.locator('summary').click();
  await expect(order).toContainText('authq_selected');
  await page.reload();
  await expect(order).toContainText('刚入库的题');
});

test('PR 18 drafts restore both original paper modes and keep the shared mode flag on edits', async ({ page }) => {
  await openRooms(page, (route, url) => route.fulfill({ json: url.pathname.endsWith('/questions')
    ? { items: [] } : { items: [], next_cursor: null, meta: { ...meta, current_template: { title: '原有试卷', can_create: true, version: 'v1' } } } }));
  for (const [id, customPaper] of [['a', false], ['b', true], ['c', undefined]]) {
    const key = 'vibeeval:paper:teacher:' + id;
    const custom = customPaper !== false;
    await page.evaluate(({ key, customPaper }) => sessionStorage.setItem(key, JSON.stringify({
      requestKey: 'original-key', name: '老草稿', expiry: '', selection: { items: [], sameRepository: null }, customPaper,
    })), { key, customPaper });
    await page.goto('/admin/r2/rooms?draft=' + id + '&scope=mine');
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('创建房间');
    await expect(page.getByLabel('考生姓名')).toHaveValue('老草稿');
    await page.getByLabel('考生姓名').fill('恢复后修改');
    await page.reload();
    await expect(page.getByLabel('考生姓名')).toHaveValue('恢复后修改');
    const saved = await page.evaluate(key => JSON.parse(sessionStorage.getItem(key)), key);
    expect(saved).toMatchObject({ customPaper: custom, fixed: !custom });
  }
});

test('task summaries separate failed uploads from binding failures and unknown R2 paths do not open the archive', async ({ page }) => {
  const task = { id: 'author_' + 'a'.repeat(32), created_at: 1800000000, titles: ['任务中的首题'], imported: 1, failed: 1 };
  const requests = [];
  await openRooms(page, (route, url) => {
    requests.push(url.pathname);
    if (url.pathname.endsWith('/authoring')) return route.fulfill({ json: { tasks: [task], questions: [] } });
    if (url.pathname.endsWith(task.id)) return route.fulfill({ json: { ...task, items: [
      { title: '校验未通过', kind: 'code_review', status: 'failed', item_key: 'bad', selectable: false, message: '缺少私有评分' },
      { title: '等待修复资源', kind: 'bug_fix', status: 'imported', binding_status: 'failed', item_key: 'other',
        question_version_id: 'archived', repository: 'Datasette', source_version: 'v1', selectable: false, message: '镜像不匹配' },
    ] } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  await page.goto('/admin/r2/authoring/');
  await expect(page).toHaveTitle('命题工作台 · VibeEval');
  const home = page.getByRole('link', { name: /任务中的首题/ });
  await expect(home).toContainText('已入库 1 题 · 待修正 1 题');
  await home.click();
  await expect(page).toHaveTitle('出题任务 · VibeEval');
  await expect(page.getByText('已入库 · 校验失败')).toBeVisible();
  await expect(page.getByText('缺少私有评分')).toBeVisible();
  await expect(page.getByText('历史 Bug 修复', { exact: false })).toBeVisible();
  await page.goto('/admin/r2/not-a-page');
  await expect(page).toHaveTitle('页面不存在 · VibeEval');
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible();
  expect(requests.some(path => path.includes('/submissions'))).toBeFalsy();
  await page.getByRole('link', { name: /返回考官工作台/ }).click();
  await expect(page).toHaveTitle('考官工作台 · VibeEval');
});

test('an archived ZIP retries only its original version, keeps an unrelated file selection and returns to the same draft', async ({ page }) => {
  const id = 'author_' + 'b'.repeat(32);
  const version = 'authq_' + 'f'.repeat(64);
  const q = { question_id: 'column-statistics', title: '需要重新校验的题', question_version_id: version,
    repository_id: 'datasette', kind: 'feature_extension', source_commit: 'd'.repeat(40) };
  const task = { id, created_at: 1800000000 };
  const zip = Buffer.from([80, 75, 3, 4, 0, 128, 255]);
  let attempts = 0;
  let ready = false;
  const imports = [];
  const item = () => ({ ...q, item_key: q.question_id, task_id: id, status: 'imported', repository: 'Datasette',
    binding_status: ready ? 'ready' : 'pending', selectable: ready,
    message: ready ? '' : '题目资源绑定未完成（RELEASE_UNAVAILABLE · binding.manifest）' });
  await openRooms(page, (route, url) => {
    const path = url.pathname;
    const listed = { ...q, import_status: ready ? 'ready' : 'validating' };
    if (path.endsWith('/questions')) return route.fulfill({ json: { items: url.searchParams.has('import_status') && !ready ? [] : [listed] } });
    if (path.endsWith('/versions/' + version)) return route.fulfill({ json: { ...listed, message: item().message } });
    if (path.endsWith('/authoring')) return route.fulfill({ json: { tasks: [task], questions: [
      item(), { ...item(), question_version_id: 'other-version', item_key: 'other', title: '同任务的另一题' },
    ] } });
    if (path.endsWith('/' + id)) return route.fulfill({ json: { ...task, items: [item()] } });
    if (path.endsWith('/' + id + '/items/column-statistics/package')) {
      attempts++;
      if (attempts === 1) return route.fulfill({ status: 503, json: { detail: '原题包暂时无法读取' } });
      return route.fulfill({ contentType: 'application/zip', body: zip });
    }
    if (path.endsWith('/' + id + '/items')) {
      imports.push(route.request().postDataBuffer());
      ready = true;
      return route.fulfill({ json: item() });
    }
    return route.fulfill({ json: { meta, items: [], next_cursor: null } });
  });
  const btn = name => page.getByRole('button', { name, exact: true });
  await btn('创建房间').click();
  await page.getByLabel('考生姓名').fill('原卷考生');
  const draft = new URL(page.url()).searchParams.get('draft');
  await btn('从题库选题').click();
  await btn('我的题库').click();
  await btn('题目版本 ' + q.title).click();
  await expect(page.getByText(/尚未登记此版本/)).toBeVisible();
  await expect(btn('加入当前试卷 ' + q.title)).toHaveCount(0);
  await page.getByRole('link', { name: '查看对应入库记录' }).click();
  await expect(page.getByText('同任务的另一题')).toHaveCount(0);
  await page.getByRole('link', { name: new RegExp(q.title) }).click();
  await page.getByLabel('题目 ZIP').setInputFiles({ name: 'other.zip', mimeType: 'application/zip', buffer: Buffer.from('different') });
  await btn('重新校验资源').click();
  await expect(page.getByRole('alert')).toHaveText('原题包暂时无法读取');
  expect(imports).toHaveLength(0);
  await btn('重新校验资源').click();
  await expect(page.getByText('资源校验通过，可以组卷。')).toBeVisible();
  await expect(page.getByText('other.zip')).toBeVisible();
  expect(imports).toEqual([zip]);
  await page.getByRole('link', { name: '在题库中查看 ' + q.title }).click();
  await btn('加入当前试卷 ' + q.title).click();
  await page.getByRole('link', { name: /返回当前组卷/ }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('原卷考生');
  await expect(page.getByLabel('本场题序')).toContainText(q.title);
  expect(new URL(page.url()).searchParams.get('draft')).toBe(draft);
});

test('same title and source use disambiguated version hints through filtering, reorder and creation', async ({ page }) => {
  const versions = ['abcdf1181402', 'abcdf1181533'].map(id => 'authq_' + id + '0'.repeat(52));
  const questions = versions.map(question_version_id => ({ question_version_id,
    title: '表操作审阅', kind: 'code_review', import_status: 'ready', repository_id: 'TinyDB', source_commit: 'd'.repeat(40) }));
  const created = room('同名题验收');
  let body;
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: questions } });
    if (route.request().method() === 'POST') {
      body = route.request().postDataJSON();
      return route.fulfill({ json: { room: created, token: 'fixture-version', entry_url: '/entry' } });
    }
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  const btn = name => page.getByRole('button', { name, exact: true });
  await page.getByRole('button', { name: '创建房间' }).click();
  await page.getByRole('button', { name: '从题库选题' }).click();
  await page.getByLabel('搜索题目').fill('1533');
  await expect(page.locator('.bank-items li')).toHaveCount(1);
  await btn('加入当前试卷 表操作审阅 · 版本 abcdf1181533').click();
  await page.getByRole('link', { name: /返回当前组卷/ }).click();
  await btn('添加 表操作审阅 · 版本 abcdf1181402').click();
  await page.getByLabel('仓库范围').selectOption('true');
  await page.setViewportSize({ width: 390, height: 844 });
  await btn('上移 表操作审阅 · 版本 abcdf1181402').click();
  await page.reload();
  await expect(page.getByLabel('本场题序').locator('summary')).toHaveText([/版本 abcdf1181402/, /版本 abcdf1181533/]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.getByLabel('考生姓名').fill(created.candidate_name);
  await page.getByLabel(/入场截止/).fill(new Date(Date.now() + 86400000).toISOString().slice(0, 10) + 'T12:00');
  await btn('生成凭证').click();
  await expect.poll(() => body?.paper).toEqual({
    items: versions.map(question_version_id => ({ question_version_id })), same_repository_only: true,
  });
});

test('a revision keeps the original ZIP private, reuses its key after a lost reply and preserves the paper', async ({ page }) => {
  const old = 'author_' + 'a'.repeat(32);
  const next = 'author_' + 'c'.repeat(32);
  const item = { task_id: old, title: '表操作审阅', kind: 'code_review', item_key: 'tinydb-review', status: 'imported',
    repository: 'TinyDB', question_version_id: 'authq_' + 'f'.repeat(64), selectable: true };
  const original = { ...item, import_status: 'ready', question_id: item.item_key, repository_id: 'TinyDB', source_commit: 'd'.repeat(40) };
  const keys = [];
  const task = { id: old, created_at: 1800000000 };
  let upload;
  let zipPath;
  await openRooms(page, (route, url) => {
    const path = url.pathname;
    if (path.endsWith('/questions')) return route.fulfill({ json: { items: [original] } });
    if (path.endsWith('/versions/' + item.question_version_id)) return route.fulfill({ json: original });
    if (path.endsWith('/authoring')) {
      if (route.request().method() === 'GET') return route.fulfill({ json: { tasks: [task], questions: [item] } });
      keys.push(route.request().postDataJSON().request_key);
      if (keys.length === 1) return route.abort();
      return route.fulfill({ json: { ...task, id: next } });
    }
    if (path.endsWith('/' + old)) return route.fulfill({ json: { ...task, items: [item] } });
    if (path.endsWith('/' + next)) return route.fulfill({ json: { ...task, id: next, items: upload ? [upload] : [] } });
    if (path.endsWith('/package')) {
      zipPath = path;
      return route.fulfill({ contentType: 'application/zip', body: Buffer.from('zip') });
    }
    if (path.endsWith('/' + next + '/items')) {
      upload = { ...item, task_id: next, question_version_id: 'authq_' + 'e'.repeat(64) };
      return route.fulfill({ json: upload });
    }
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  const btn = name => page.getByRole('button', { name, exact: true });
  await btn('创建房间').click();
  await btn('我的题库').click();
  await btn('添加 表操作审阅').click();
  await page.getByLabel('考生姓名').fill('原卷考生');
  const draft = new URL(page.url()).searchParams.get('draft');
  await btn('从题库选题').click();
  await btn('我的题库').click();
  await btn('题目版本 表操作审阅').click();
  await page.getByRole('link', { name: '查看对应入库记录' }).click();
  await page.getByRole('link', { name: /表操作审阅/ }).click();
  await page.getByText('版本信息', { exact: true }).click();
  const revise = btn('新建修订任务');
  const zip = { name: 'revision.zip', mimeType: 'application/zip', buffer: Buffer.from('repacked') };
  await page.getByLabel('题目 ZIP').setInputFiles(zip);
  page.once('dialog', dialog => dialog.dismiss());
  await revise.click();
  await expect(page.getByText(zip.name)).toBeVisible();
  expect(keys).toHaveLength(0);
  await page.getByLabel('题目 ZIP').setInputFiles([]);
  await revise.click();
  await expect(page.getByRole('alert')).toContainText('连接');
  await revise.click();
  await expect(btn('下载原题包')).toBeVisible();
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  await page.reload();
  const url = new URL(page.url());
  expect(url.searchParams.get('revise')).toBe(old + ':' + item.item_key);
  expect(url.searchParams.get('return_to')).toContain(draft);
  const [download] = await Promise.all([page.waitForEvent('download'), btn('下载原题包').click()]);
  expect(download.suggestedFilename()).toBe('tinydb-review-original.zip');
  expect(zipPath).toBe('/api/v1/admin/r2/authoring/' + old + '/items/tinydb-review/package');
  await btn('复制任务说明').click();
  await expect(page.getByText('已复制任务说明。')).toBeVisible();
  const clipboard = await page.evaluate(() => navigator.clipboard.readText());
  expect(clipboard).toContain('任务编号：' + next);
  expect(clipboard).toContain(url.href);
  expect(clipboard).toContain('保留题目编号 tinydb-review');
  await page.getByLabel('题目 ZIP').setInputFiles(zip);
  await btn('上传题目').click();
  await expect(page.getByText('新版本已入库，可以组卷。')).toBeVisible();
  await page.reload();
  await expect(page.locator('.instruction-preview pre')).toContainText('本次修订已经入库');
  await page.getByRole('link', { name: '返回题库' }).click();
  await page.getByRole('link', { name: /返回当前组卷/ }).click();
  await expect(page.getByLabel('考生姓名')).toHaveValue('原卷考生');
  await page.getByLabel('本场题序').locator('summary').click();
  await expect(page.getByLabel('本场题序')).toContainText(item.question_version_id);
  expect(new URL(page.url()).searchParams.get('draft')).toBe(draft);
});

test('revision URLs verify both tasks, reject malformed references and allow recovery without the source', async ({ page }) => {
  const id = 'author_' + 'b'.repeat(32);
  const source = 'author_' + 'e'.repeat(32);
  const requests = [];
  await openRooms(page, (route, url) => {
    if (url.pathname.endsWith('/' + id)) return route.fulfill({ json: { id, created_at: 1800000000, items: [] } });
    if (url.pathname.endsWith('/rooms')) return route.fulfill({ json: { items: [], next_cursor: null, meta } });
    requests.push(url.pathname);
    return route.fulfill({ status: 404, json: { detail: '未找到出题任务' } });
  });
  const path = '/admin/r2/authoring/' + id;
  const revise = ref => page.goto(path + '?' + new URLSearchParams({ revise: ref, return_to: '/admin/r2/rooms?draft=a&scope=mine' }));
  for (const ref of [id + ':same', source + ':../other', source + ':two:keys']) {
    await revise(ref);
    await expect(page.getByRole('alert')).toContainText('原题引用无效');
  }
  expect(requests).toEqual([]);
  await revise(source + ':tinydb-review');
  await expect(page.getByRole('alert')).toHaveText('未找到出题任务');
  expect(requests).toEqual(['/api/v1/admin/r2/authoring/' + source]);
  await expect(page.getByRole('button', { name: '下载原题包' })).toHaveCount(0);
  await expect(page.getByLabel('题目 ZIP')).toHaveCount(0);
  await page.getByRole('link', { name: '仅打开本次任务' }).click();
  await expect(page.getByLabel('题目 ZIP')).toBeAttached();
  await expect(page.getByRole('link', { name: '返回组卷' })).toHaveAttribute('href', '/admin/r2/rooms?draft=a&scope=mine');
  expect(new URL(page.url()).searchParams.has('revise')).toBe(false);
});

test('a revision distinguishes identical content, a changed key and an unrelated upload response', async ({ page }) => {
  const old = 'author_' + 'a'.repeat(32);
  const id = 'author_' + 'd'.repeat(32);
  const item = { task_id: old, title: '审阅', item_key: 'review', kind: 'code_review', status: 'imported',
    selectable: true, repository: 'TinyDB', question_version_id: 'authq_' + '7'.repeat(64) };
  const responses = [item, { ...item, task_id: id }, { ...item, task_id: id, item_key: 'other' }];
  await openRooms(page, (route, url) => {
    const path = url.pathname;
    if (path.endsWith('/' + old)) return route.fulfill({ json: { id: old, created_at: 1800000000, items: [item] } });
    if (path.endsWith('/' + id)) return route.fulfill({ json: { id, created_at: 1800000000, items: [] } });
    if (path.endsWith('/items')) return route.fulfill({ json: responses.shift() });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  await page.goto('/admin/r2/authoring/' + id + '?revise=' + old + ':review');
  for (const notice of ['返回的题目版本与原记录不一致', '内容未变化，沿用原版本', '题目编号不同，已按上传的编号入库']) {
    await page.getByLabel('题目 ZIP').setInputFiles({ name: 'zip.zip', mimeType: 'application/zip', buffer: Buffer.from('zip') });
    await page.getByRole('button', { name: '上传题目' }).click();
    await expect(page.getByText(notice)).toBeVisible();
  }
  await expect(page.locator('.import-records li')).toHaveCount(2);
});

test('long public prompts open a focused reader without moving or submitting the current draft', async ({ page }) => {
  const q = { question_id: 'review', question_version_id: 'v1', kind: 'code_review', repository_id: 'TinyDB',
    source_commit: 'e'.repeat(40), import_status: 'ready', title: '审阅' + 'long'.repeat(25) };
  const short = { ...q, question_id: 'short', question_version_id: 'v2', title: '短题面' };
  const body = ['## 审阅任务', '正文 '.repeat(500), '| 操作 | 代码 |\n|---|---|\n| 写入 | insert |', '原题最后一段'].join('\n\n');
  const calls = [];
  await openRooms(page, (route, url) => {
    if (route.request().method() === 'POST') calls.push(url.pathname);
    if (url.pathname.endsWith('/questions')) return route.fulfill({ json: { items: [q, short] } });
    if (url.pathname.endsWith('/versions/v1')) return route.fulfill({ json: { ...q, questions: [{ title: q.title, body }] } });
    if (url.pathname.endsWith('/versions/v2')) return route.fulfill({ json: { ...short, questions: [{ title: short.title, body: '全部题面' }] } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  const btn = name => page.getByRole('button', { name, exact: true });
  await btn('创建房间').click();
  await btn('添加 短题面').click();
  await page.getByLabel('考生姓名').fill('考生甲');
  await page.setViewportSize({ width: 390, height: 844 });
  await btn('题目版本 短题面').click();
  await expect(page.getByText('全部题面')).toBeVisible();
  const open = btn('阅读完整题面');
  await expect(open).toHaveCount(0);
  await btn('题目版本 ' + q.title).click();
  await open.scrollIntoViewIfNeeded();
  await open.focus();
  const original = await page.locator('.bank-prompt').innerText();
  const y = await page.evaluate(() => window.scrollY);
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: q.title });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('columnheader', { name: '操作' })).toBeVisible();
  const reader = dialog.getByRole('region', { name: '完整题面' });
  expect(await reader.innerText()).toBe(original);
  await reader.focus();
  await page.keyboard.press('End');
  await expect(dialog.getByText('原题最后一段')).toBeInViewport();
  await expect(btn('关闭')).toBeInViewport();
  expect(await reader.evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(open).toBeFocused();
  expect(await page.evaluate(() => window.scrollY)).toBe(y);
  await page.setViewportSize({ width: 1440, height: 900 });
  await open.click();
  await btn('关闭').click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByLabel('考生姓名')).toHaveValue('考生甲');
  await expect(page.getByLabel('本场题序').getByRole('listitem')).toHaveCount(1);
  expect(calls).toEqual([]);
});

test('home monitors authenticated room status and opens the existing workflows', async ({ page }) => {
  let reads = 0;
  await openRooms(page, (route, url) => {
    const status = url.searchParams.get('status');
    if (status === 'in_progress') {
      reads++;
      return route.fulfill({ json: {
        items: [{ ...room('正在作答'), exam_status: 'in_progress' }], next_cursor: 'fixture', meta,
      } });
    }
    if (status === 'invited') return route.fulfill({ status: 503, json: { detail: '暂时不可用' } });
    return route.fulfill({ json: { items: [], next_cursor: null, meta } });
  });
  await page.goto('/admin/r2');
  const monitor = page.getByRole('complementary', { name: '考试监管' });
  const summary = monitor.getByRole('list', { name: '房间状态摘要' });
  await expect(summary.getByText('考试中', { exact: true })).toBeVisible();
  await expect(summary.getByRole('listitem').filter({ hasText: '已交卷' }).getByText('无', { exact: true })).toBeVisible();
  await expect(monitor.getByRole('link', { name: /正在作答/ })).toHaveCount(0);
  await expect(monitor.getByRole('alert')).toHaveText('待入场读取失败');
  const details = monitor.getByText('查看明细', { exact: true });
  await details.focus();
  await page.keyboard.press('Enter');
  await expect(monitor.getByRole('link', { name: /正在作答/ })).toBeVisible();
  await expect(monitor.getByText('暂时无法读取，请刷新。')).toBeVisible();
  await expect(monitor.getByRole('link', { name: '阅卷列表' })).toHaveAttribute('href', '/admin/r2/rooms?view=review');
  const previousReads = reads;
  await monitor.getByRole('button', { name: '刷新考试监管' }).click();
  await expect.poll(() => reads).toBeGreaterThan(previousReads);
  await monitor.getByRole('link', { name: '查看全部考试中房间' }).click();
  await expect(page.getByLabel('考试状态')).toHaveValue('in_progress');
  await expect(page.getByRole('heading', { name: '正在作答' })).toBeVisible();
  await page.getByLabel('考试状态').selectOption('');
  await expect(page).toHaveURL(/rooms$/);
  await page.reload();
  await expect(page.getByLabel('考试状态')).toHaveValue('');
});
