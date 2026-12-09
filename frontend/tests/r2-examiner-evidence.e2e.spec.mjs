import { expect, test } from '@playwright/test';

for (const failure of ['readback', 'lost-reply', 'not-published']) {
  test(`publication recovery checks the stored result after ${failure}`, async ({ page }) => {
    const sid = 'submission_history';
    let readsUnavailable = true;
    let publications = 0;
    await page.route('**/api/v1/admin/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/me')) return route.fulfill({ json: {
        username: 'reviewer', name: '考官', expires_at: 1900010000, server_time: 1900000000,
      } });
      if (path.endsWith('/publish')) {
        publications++;
        if (failure !== 'readback' && publications === 1) return route.abort('failed');
        readsUnavailable = failure === 'readback';
        return route.fulfill({ json: {} });
      }
      if (path.endsWith('/materials')) {
        if (readsUnavailable) {
          return route.fulfill({ status: 503, json: { detail: '封存材料暂时无法读取' } });
        }
        const published = publications > (failure === 'not-published' ? 1 : 0);
        return route.fulfill({ json: {
          metadata: { title: '审阅', candidate_name: '考生', kind: 'text' }, revision: 'rubric',
          questions: [], answers: {}, rubric: [], files: [], basis: {},
          components: { answers: { status: 'suggested' }, examiner_review: {
            scores: {}, reason: '原报告', gap_reviewed: false, raw: 0, final: published ? null : 0,
          } },
          exam: { stages: [{ title: '审阅', submission_id: sid, score: 0 }], revision: 'exam',
            total: 0, ready: true, publication: published ? { examiner: 'reviewer', published_at: 1 } : null },
        } });
      }
      return route.fulfill({ status: 404 });
    });
    await page.goto('/admin/r2/four/' + sid);
    await expect(page.getByRole('alert')).toBeVisible();
    readsUnavailable = false;
    await page.getByRole('button', { name: '重新读取封存材料' }).click();
    await page.getByRole('button', { name: '核对并发布' }).click();
    const confirm = page.getByRole('button', { name: '确认发布整场成绩' });
    await confirm.click();
    await expect(page.getByText(failure === 'readback' ? '操作已完成，请读取最新评分记录。' : '发布结果尚未确认，请读取最新评分记录。')).toBeVisible();
    await expect(confirm).toBeDisabled();
    await expect(page.getByRole('button', { name: '保存本题评定' })).toBeDisabled();
    readsUnavailable = false;
    await page.getByRole('button', { name: '读取最新评分记录' }).click();
    if (failure === 'not-published') {
      await page.getByRole('button', { name: '核对并发布' }).click();
      await confirm.click();
    }
    await expect(page.getByText('本题发布成绩 0 分')).toBeVisible();
    await expect(page.getByText('已由 reviewer 确认发布')).toBeVisible();
    await expect(page.getByText(/仍有分项待复核/)).toHaveCount(0);
    await expect(page.getByRole('alert')).toHaveCount(0);
    expect(publications).toBe(failure === 'not-published' ? 2 : 1);
  });
}

test('examiner opens the event cited by a process claim and can return to the full timeline', async ({ page }) => {
  let legacy = false;
  const stages = [{ submission_id: 'submission_test', title: '业务拓展', score: null }];
  const events = [
    { id: 'event-one', actor: 'candidate', kind: 'message', data: { text: '**先核对**边界' } },
    { id: 'event-two', actor: 'agent', kind: 'edit', data: { path: 'main.py', status: 'succeeded',
      diff: '--- before\n+++ after\n@@ -1 +1 @@\n-old\n+new' } },
  ];
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: { username: 'reviewer', name: '考官', expires_at: Math.floor(Date.now() / 1000) + 500, server_time: Math.floor(Date.now() / 1000) } });
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '业务拓展', candidate_name: '考生', kind: 'code' }, revision: 'initial',
      questions: [], answers: {}, rubric: [], files: [],
      basis: { evidence: { completeness: 'complete' } }, fixed_answers: {},
      components: { answers: { status: 'suggested' }, process: { status: 'suggested', suggestion: legacy
        ? { score: 7, reason: '历史整体评价', evidence: [{ event_id: 'event-one' }] }
        : { score: 7, claims: [
          { text: '先核对边界。', evidence: [{ event_id: 'event-one' }] },
          { text: '之后修改代码。', evidence: [{ event_id: 'event-two' }] },
        ], review_note: '' } } },
      exam: { stages, revision: 'exam', ready: false, publication: null },
    } });
    if (path.endsWith('/evidence')) {
      const id = new URL(route.request().url()).searchParams.get('event_id');
      return route.fulfill({ json: { items: id ? events.filter(event => event.id === id) : events, next_cursor: null,
        related: { 'event-two': [{ id: 'event-one', kind: 'approval', status: 'approved' }] },
      } });
    }
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/admin/r2/four/submission_test');
  const secondClaim = page.locator('.review-process li', { hasText: '之后修改代码。' });
  const footnote = secondClaim.getByRole('button', { name: '查看依据 2' });
  await footnote.focus();
  await footnote.press('Enter');
  const target = page.locator('#event-two');
  await expect(target).toBeFocused();
  await expect(target).toHaveAttribute('open', '');
  const diff = target.locator('details.evidence-diff');
  await expect(diff.locator('summary')).toContainText('main.py +1 −1');
  await expect(diff.locator('pre')).toBeHidden();
  await diff.locator('summary').click();
  await expect(diff.locator('pre')).toContainText('+new');

  await target.getByRole('button', { name: '关联审批 · 已批准' }).click();
  await expect(page.locator('#event-one')).toBeFocused();
  await page.getByRole('button', { name: '从头查看完整过程' }).click();
  const first = page.locator('#event-one');
  await expect(first.locator('summary')).toContainText('考生');
  await first.locator('summary').click();
  await expect(first.locator('.agent-markdown')).toBeHidden();
  await first.locator('summary').click();
  await expect(first.locator('.agent-markdown strong')).toHaveText('先核对');
  expect(await page.locator('.review-event').evaluateAll(events => events.map(event => event.id))).toEqual(['event-one', 'event-two']);

  legacy = true;
  await page.reload();
  await expect(page.getByText('历史整体评价')).toBeVisible();
  await expect(page.getByText('整段参考依据')).toContainText('1');
});

test('examiner can retry unavailable answer grading and save after it passes', async ({ page }) => {
  const attempts = [{ failure: 'MODEL_UNAVAILABLE' }, { failure: 'MODEL_UNAVAILABLE' }];
  let recovered = false;
  let processSuggested = false;
  let review = null;
  const now = Math.floor(Date.now() / 1000);
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: {
      username: 'reviewer', name: '考官', expires_at: now + 500, server_time: now,
    } });
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '业务拓展', candidate_name: '考生', kind: 'code' },
      revision: processSuggested ? 'process-suggested' : recovered ? 'recovered' : 'failed',
      questions: [], answers: {}, rubric: [], files: [], basis: {},
      fixed_answers: recovered ? { 'q1.check': 7, 'q2.check': 7 } : null,
      retry_unavailable_after: recovered ? null : 2,
      components: {
        answers: { status: recovered ? 'suggested' : 'needs_review', attempts },
        process: processSuggested ? { status: 'suggested', suggestion: { score: 8 } } : undefined,
        examiner_review: review,
      },
      exam: { stages: [], revision: 'exam', ready: false, publication: null },
    } });
    if (path.endsWith('/suggest')) {
      expect(route.request().postDataJSON()).toEqual({ retry_unavailable_after: 2 });
      recovered = true;
      attempts.push({ failure: null });
      return route.fulfill({ json: {} });
    }
    if (path.endsWith('/review')) {
      expect(route.request().postDataJSON()).toMatchObject({ revision: 'process-suggested', scores: { 'process.total': 6 }, reason: '核对依据' });
      review = { scores: { 'process.total': 6 }, reason: '核对依据', gap_reviewed: false, raw: 90, final: 90 };
      return route.fulfill({ json: review });
    }
    if (path.endsWith('/suggest-process')) {
      processSuggested = true;
      return route.fulfill({ json: {} });
    }
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/admin/r2/four/submission_test');
  const save = page.getByRole('button', { name: '保存本题评定' });
  await expect(save).toBeDisabled();
  await page.getByRole('button', { name: '重新运行 AI 问答评分' }).click();
  await expect(page.getByText(/AI 问答评分（只读） · 14 \/ 20/)).toBeVisible();
  await expect(page.getByText('模型评分记录（3 次）')).toBeVisible();
  await expect(save).toBeEnabled();
  await page.getByRole('spinbutton', { name: 'process.total' }).fill('6');
  await page.getByLabel('评定依据及调整原因').fill('核对依据');
  await page.getByRole('button', { name: '生成 AI 过程建议' }).click();
  await expect(page.getByText('AI 过程建议：8 / 10')).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'process.total' })).toHaveValue('6');
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('核对依据');
  await save.click();
  await expect(page.getByText(/本题最终 90 分/)).toBeVisible();
});

test('a concurrent examiner review leaves the open draft on its original revision', async ({ page }) => {
  let changed = false;
  let submitted;
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: {
      username: 'reviewer', name: '考官', expires_at: 1900010000, server_time: 1900000000,
    } });
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '业务拓展', candidate_name: '考生', kind: 'code' },
      revision: changed ? 'other-review' : 'original', questions: [], answers: {}, rubric: [], files: [], basis: {},
      fixed_answers: { q1: 6 }, components: { answers: { status: 'suggested' },
        examiner_review: changed ? { scores: { 'process.total': 9 }, reason: '另一份评定', gap_reviewed: false } : null },
      exam: { stages: [], ready: false, publication: null },
    } });
    if (path.endsWith('/suggest-process')) { changed = true; return route.fulfill({ json: {} }); }
    if (path.endsWith('/review')) {
      submitted = route.request().postDataJSON();
      return route.fulfill({ status: 409, json: { detail: '评分记录已更新' } });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto('/admin/r2/four/submission_test');
  await page.getByRole('spinbutton', { name: 'process.total' }).fill('5');
  await page.getByLabel('评定依据及调整原因').fill('当前草稿');
  await page.getByRole('button', { name: '生成 AI 过程建议' }).click();
  await expect(page.getByText(/请保留草稿内容/)).toBeVisible();
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('当前草稿');
  await page.getByRole('button', { name: '保存本题评定' }).click();
  await expect(page.getByText('评分记录已更新', {exact:true})).toBeVisible();
  expect(submitted.revision).toBe('original');
  await page.reload();
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('另一份评定');
});
