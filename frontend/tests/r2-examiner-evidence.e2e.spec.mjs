import { expect, test } from '@playwright/test';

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
      const after = Number(new URL(route.request().url()).searchParams.get("after"));
      return route.fulfill({ json: { items: id ? events.filter(event => event.id === id) : events.slice(after, after + 1), next_cursor: !id && after === 0 ? 1 : null,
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
  await page.getByRole("button", { name: "加载更多记录" }).click();
  expect(await page.locator('.review-event').evaluateAll(events => events.map(event => event.id))).toEqual(['event-one', 'event-two']);

  legacy = true;
  await page.reload();
  await expect(page.getByText('历史整体评价')).toBeVisible();
  await expect(page.getByText('整段参考依据')).toContainText('1');
});

test('examiner can retry unavailable answer grading and save after it passes', async ({ page }) => {
  const attempts = [{ failure: 'MODEL_UNAVAILABLE' }, { failure: 'MODEL_UNAVAILABLE' }];
  let recovered = false;
  const writes = [];
  let review = null;
  let processReview = null;
  const now = Math.floor(Date.now() / 1000);
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: {
      username: 'reviewer', name: '考官', expires_at: now + 500, server_time: now,
    } });
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '业务拓展', candidate_name: '考生', kind: 'code' },
      revision: (recovered ? 'recovered-' : 'failed-') + writes.length,
      questions: [], answers: {}, rubric: [], files: [], basis: {},
      suggested_scores: { 'process.total': 2 }, fixed_answers: recovered ? { 'q1.check': 7, 'q2.check': 7 } : null,
      supports_process_review: true,
      retry_unavailable_after: recovered ? null : 2,
      components: {
        objective: { status: 'completed', score: 70 },
        answers: { status: recovered ? 'suggested' : 'needs_review', attempts },
        process: { status: 'suggested', suggestion: { score: 2, claims: [] } },
        examiner_review: review,
        process_review: processReview,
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
      const body = route.request().postDataJSON();
      expect(body.revision).toBe((recovered ? 'recovered-' : 'failed-') + writes.length);
      writes.push(body);
      if (!recovered) {
        processReview = { ...body, raw: null, final: null };
        return route.fulfill({ json: processReview });
      }
      const final = 84 + body.scores['process.total'];
      review = { scores: body.scores, reason: body.reason, gap_reviewed: false, raw: final, final };
      processReview = null;
      return route.fulfill({ json: review });
    }
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/admin/r2/four/submission_test');
  const save = page.getByRole('button', { name: '保存本题评定' });
  await expect(save).toBeEnabled();
  await page.getByRole('button', { name: '采用过程建议' }).click();
  const processScore = page.getByRole('spinbutton', { name: 'process.total' });
  const pending = page.getByRole('checkbox', { name: '待复核' });
  await expect(processScore).toHaveValue('2');
  await processScore.fill('6');
  await save.click();
  await expect(page.getByLabel('调整原因（必填）')).toBeFocused();
  expect(writes).toHaveLength(0);
  await page.getByLabel('调整原因').fill('核对依据');
  await processScore.press('Enter');
  expect(writes).toHaveLength(0);
  await save.click();
  await expect(page.getByText('过程评定已保存，本题总分待定。')).toBeVisible();
  await page.reload();
  await expect(processScore).toHaveValue('6');
  await pending.check();
  await expect(processScore).toBeDisabled();
  await page.getByLabel('缺少的依据').fill('需核对终端记录');
  await page.getByLabel('调整原因').fill('核对依据');
  await save.click();
  await expect(page.getByText('过程评定已保存，本题总分待定。')).toBeVisible();
  expect(writes[1].scores['process.total']).toBeNull();
  await page.reload();
  await expect(page.getByRole('button', { name: '保存本页草稿' })).toHaveCount(0);
  await expect(pending).toBeChecked();
  await expect(page.getByLabel('调整原因')).toHaveValue('核对依据');
  await page.getByRole('button', { name: '重新运行 AI 问答评分' }).click();
  await expect(pending).toBeChecked();
  await expect(page.getByLabel('缺少的依据')).toHaveValue('需核对终端记录');
  await pending.uncheck();
  await processScore.fill('6');
  await expect(page.getByText(/AI 问答评分（只读） · 14 \/ 20/)).toBeVisible();
  await expect(page.getByText('模型评分记录（3 次）')).toBeVisible();
  await expect(save).toBeEnabled();
  await expect(page.getByLabel('调整原因（必填）')).toHaveValue('');
  await page.getByLabel('调整原因').fill('核对依据');
  await page.getByRole('button', { name: '整场成绩与发布' }).click();
  await expect(page.getByText('本题有未保存的修改，请返回本题保存。')).toBeVisible();
  await expect(page.getByRole('button', { name: '核对并发布' })).toBeDisabled();
  await page.getByRole('button', { name: '返回本题阅卷' }).click();
  await expect(page.getByLabel('调整原因')).toHaveValue('核对依据');
  await save.click();
  await expect(page.getByText(/本题最终 90 分/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/本题最终 90 分/)).toBeVisible();
  await expect(page.getByText('已恢复本页草稿，尚未提交评定。')).toHaveCount(0);
  expect(writes).toHaveLength(3);
  expect(writes[2].scores['process.total']).toBe(6);

  // A verified AI answer and a valid saved review make an accidental submit possible here.
  await page.getByRole('button', { name: '采用过程建议' }).click();
  await expect(processScore).toHaveValue('2');
  await expect(page.getByLabel('调整原因（选填）')).toHaveValue('');
  await page.getByLabel('调整原因').fill('补充核对操作记录');
  await processScore.fill('8');
  await processScore.press('Enter');
  await expect(page.getByText(/本题最终 90 分/)).toBeVisible();
  expect(writes).toHaveLength(3);
  await save.focus();
  await save.press('Enter');
  await expect(page.getByText(/本题最终 92 分/)).toBeVisible();
  expect(writes).toHaveLength(4);
  expect(writes[3]).toMatchObject({ scores: { 'process.total': 8 }, reason: '补充核对操作记录' });
  await page.reload();
  await expect(processScore).toHaveValue('8');
  await expect(page.getByLabel('调整原因')).toHaveValue('补充核对操作记录');
});

test('examiner can resolve two missing AI marks without changing the other marks', async ({ page }) => {
  const plan = { 'q1.goal': 0, 'q1.check': null, 'q2.coverage': null };
  const writes = [];
  let saved = null;
  let held = null;
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: {
      username: 'examiner', name: '考官', server_time: 1, expires_at: 3601,
    } });
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '业务拓展', candidate_name: '样例', kind: 'code' },
      revision: 'v' + writes.length, questions: [], answers: {}, files: [], basis: {},
      rubric: Object.keys(plan).map(key => ({
        key, answer_id: key.split('.')[0], group: 'answers', label: key, maximum: 4,
      })),
      suggested_scores: { 'process.total': 2 }, answer_review_plan: plan, supports_process_review: true, fixed_answers: null,
      components: {
        answers: { status: 'needs_review' }, objective: { status: 'completed', score: 30 },
        process: { status: 'suggested', suggestion: {
          score: 2, claims: [{ text: '运行了现有测试并记录结果。', evidence: [] }],
        } }, examiner_review: saved, process_review: held,
      },
      exam: { stages: [], revision: 'exam', ready: !!saved, publication: null },
    } });
    if (path.endsWith('/review')) {
      const body = route.request().postDataJSON();
      writes.push(body);
      if (Object.keys(body.reviewed_answers).length !== 2) {
        held = { ...body, raw: null, final: null };
        return route.fulfill({ json: held });
      }
      held = null;
      saved = { ...body, scores: { ...plan, ...body.reviewed_answers, ...body.scores }, raw: 32, final: 32 };
      return route.fulfill({ json: saved });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/admin/r2/four/submission_test');
  const score = key => page.getByRole('spinbutton', { name: key, exact: true });
  await expect(score('q1.goal')).toHaveCount(0);
  const reason = page.getByLabel('调整原因');
  await expect(reason).toHaveValue('');
  await page.getByRole('button', { name: '采用过程建议' }).click();
  expect(writes).toHaveLength(0);
  await page.getByRole('button', { name: '保存本题评定' }).click();
  await expect(page.getByText('已保存，问答评分仍待复核。')).toBeVisible();
  expect(writes[0]).toMatchObject({ scores: { 'process.total': 2 }, reviewed_answers: {}, reason: '' });
  await page.reload();
  await expect(reason).toHaveValue(writes[0].reason);
  await expect(score('q1.check')).toHaveValue('');
  await expect(score('q2.coverage')).toHaveValue('');
  await score('q1.check').fill('0');
  await score('q2.coverage').fill('0');
  await page.getByRole('button', { name: '采用过程建议' }).click();
  await page.getByLabel('调整原因').fill('核对两问的封存答案');
  expect(writes).toHaveLength(1);
  await page.getByRole('button', { name: '保存本题评定' }).click();
  await expect(page.getByText(/本题最终 32 分/)).toBeVisible();
  expect(writes[1].reviewed_answers).toEqual({ 'q1.check': 0, 'q2.coverage': 0 });
  await page.reload();
  await expect(score('q1.check')).toHaveValue('0');
  await expect(page.getByText(/问答评分 · 0 \/ 20 · 已人工复核/)).toBeVisible();
});
