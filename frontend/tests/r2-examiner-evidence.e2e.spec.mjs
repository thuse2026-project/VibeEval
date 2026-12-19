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
        objective: { status: 'completed', score: 70 },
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
  await expect(page.getByRole('button', { name: '暂存过程分' })).toBeDisabled();
  await page.getByRole('spinbutton', { name: '过程分' }).fill('6');
  await page.getByLabel('评定依据及调整原因').fill('核对依据');
  await expect(save).toHaveCount(0);
  await page.getByRole('button', { name: '重新运行 AI 问答评分' }).click();
  await expect(page.getByText(/AI 问答评分（只读） · 14 \/ 20/)).toBeVisible();
  await expect(page.getByText('模型评分记录（3 次）')).toBeVisible();
  await expect(save).toBeEnabled();
  await expect(page.getByRole('spinbutton', { name: '过程分' })).toHaveValue('6');
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('核对依据');
  await page.getByRole('button', { name: '生成 AI 过程建议' }).click();
  await expect(page.getByText('AI 过程建议：8 / 10')).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: '过程分' })).toHaveValue('6');
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('核对依据');
  await expect(page.getByText('本题有未保存的修改')).toBeVisible();
  const confirm = page.waitForEvent('dialog').then(async dialog => {
    expect(dialog.type()).toBe('confirm');
    expect(dialog.message()).toContain('替换');
    await dialog.dismiss();
  });
  await Promise.all([confirm, page.getByRole('button', { name: '采用过程建议' }).click()]);
  await expect(page.getByRole('spinbutton', { name: '过程分' })).toHaveValue('6');
  const leave = page.waitForEvent('dialog').then(async dialog => {
    expect(dialog.type()).toBe('beforeunload');
    await dialog.dismiss();
  });
  await Promise.all([leave, page.getByRole('link', { name: /返回答卷列表/ }).click({ noWaitAfter: true })]);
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
      fixed_answers: { q1: 6 }, components: { objective: { status: 'completed', score: 63 }, answers: { status: 'suggested' },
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
  await page.getByRole('spinbutton', { name: '过程分' }).fill('5');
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

const identity = { username: 'reviewer', name: '考官', expires_at: 1900010000, server_time: 1900000000 };
const reviewing = { stages: [{ submission_id: 'submission_edit', title: '审阅', score: null }],
  revision: 'exam', ready: false, publication: null };

for (const committed of [true, false]) {
  test('lost review reply is resolved by reading the submitted fields, committed=' + committed, async ({ page }) => {
    let stored;
    let posts = 0;
    await page.route('**/api/v1/admin/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/me')) return route.fulfill({ json: identity });
      if (path.endsWith('/review')) {
        if (committed) stored = { ...route.request().postDataJSON(), raw: 0, final: 0 };
        posts++;
        return route.abort('connectionfailed');
      }
      if (path.endsWith('/materials')) return route.fulfill({ json: {
        metadata: { title: '审阅', candidate_name: '考生', kind: 'text' }, revision: stored ? 'new' : 'initial',
        questions: [{ id: 'findings', title: '缺陷报告', body: '定位缺陷' }], answers: { findings: { reports: [] } },
        rubric: [{ key: 'a', group: 'answers', maximum: 10, label: '定位', answer_id: 'findings' }],
        basis: {}, files: [], exam: reviewing, components: { answers: { status: 'pending' }, examiner_review: stored },
      } });
      return route.fulfill({ status: 404 });
    });
    await page.goto('/admin/r2/four/submission_edit');
    const score = page.getByRole('spinbutton');
    const reason = page.getByLabel('评定依据及调整原因');
    const save = page.getByRole('button', { name: '保存本题评定' });
    await score.fill('1');
    await reason.fill('无报告');
    await save.click();
    await expect(page.getByText(/已填 0 \/ 1 项/)).toBeVisible();
    expect(posts).toBe(0);
    await score.fill('0');
    await reason.fill('   ');
    await save.click();
    expect(posts).toBe(0);
    await reason.fill('无报告');
    await save.click();
    await expect(page.getByText(/保存结果尚未确认/)).toBeVisible();
    await expect(save).toBeDisabled();
    await page.getByRole('button', { name: '读取最新评分记录' }).click();
    await expect(page.getByText(committed ? /本题最终 0 分/ : /草稿仍在/)).toBeVisible();
    await expect(score).toHaveValue('0');
    await expect(reason).toHaveValue('无报告');
    await expect(save).toBeEnabled();
    expect(posts).toBe(1);
  });
}

test('sealed task, file changes and read-only interview points stay separate from process review', async ({ page }) => {
  const content = 'def stats():\n    return []\n';
  let body;
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: identity });
    if (path.endsWith('/review')) {
      body = route.request().postDataJSON();
      return route.fulfill({ json: {} });
    }
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '编程', candidate_name: '代码示例', kind: 'code' }, revision: 'initial',
      task_prompts: [{ title: '编程', phase: '开发', body: '# 当时的题目\n统计筛选结果' }],
      questions: [{ id: 'q1', title: '第1问', body: '思路是什么' }],
      answers: { q1: '先核对筛选条件' }, rubric: [], basis: { code_sha256: 'b'.repeat(64) }, exam: reviewing,
      files: [{ path: 'README.md', content: '原始文档' }, { path: 'table.py', content }],
      file_changes: [{ path: 'table.py', diff: '--- a\n+++ b\n@@ -1,1 +1,1 @@\n-old\n+new', truncated: false }],
      fixed_answers: { 'q1.reason': 10, 'q2.reason': 9 },
      components: {
        objective: { status: 'completed', score: 64, groups: [{ name: '计数', passed: true, score: 4, max: 4 }] },
        answers: { status: 'suggested' }, process: { status: 'suggested', suggestion: { score: 8, reason: '已核对' } },
      },
    } });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/admin/r2/four/submission_edit');
  await expect(page.getByRole('heading', { name: '当时的题目' })).toBeVisible();
  await page.getByRole('button', { name: '冻结代码' }).click();
  await expect(page.getByLabel('查看冻结文件')).toHaveValue('table.py');
  const source = page.locator('.review-code');
  expect(await source.textContent()).toBe(content);
  await page.getByText(/与初始代码对比/).click();
  await expect(page.locator('.evidence-diff')).toContainText('+new');
  await page.getByLabel('查看冻结文件').selectOption('README.md');
  await expect(page.locator('.evidence-diff')).toHaveCount(0);
  await expect(source).toHaveText('原始文档');
  await expect(page.getByText(/AI 问答评分（只读） · 19 \/ 20/)).toBeVisible();
  await expect(page.getByRole('spinbutton')).toHaveCount(1);
  await page.getByRole('button', { name: '采用过程建议' }).click();
  await expect(page.getByRole('spinbutton')).toHaveValue('8');
  await page.getByLabel('评定依据及调整原因').fill('已复核');
  await page.getByRole('button', { name: '保存本题评定' }).click();
  await expect.poll(() => body?.scores).toEqual({ 'process.total': 8 });
});

for (const outcome of ['same', 'other', 'revised', 'published']) {
  test('reauthentication during an unsaved assessment · ' + outcome, async ({ page }) => {
    let reauthenticated = false;
    let attempts = 0;
    const changed = outcome === 'revised' || outcome === 'published';
    await page.route('**/api/v1/admin/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/me')) return route.fulfill({ json: identity });
      if (path.endsWith('/login')) {
        reauthenticated = true;
        return route.fulfill({ json: { ...identity, username: outcome === 'other' ? 'colleague' : identity.username } });
      }
      if (path.endsWith('/review')) {
        attempts++;
        return route.fulfill({ status: 401, json: { detail: '登录过期' } });
      }
      if (path.endsWith('/materials')) {
        const updated = reauthenticated && changed;
        const published = updated && outcome === 'published';
        return route.fulfill({ json: {
          metadata: { title: '审阅', candidate_name: '考生', kind: 'text' }, revision: updated ? 'new' : 'initial',
          questions: [{ id: 'a', title: '依据', body: '说明依据' }], answers: { a: '一份答卷' },
          rubric: [{ key: 'a', group: 'answers', maximum: 10, label: '定位', answer_id: 'a' }],
          basis: { content_sha256: 'v1' }, files: [],
          exam: published ? { ...reviewing, ready: true, publication: { examiner: '同事', published_at: 1800000000 },
            total: 9, stages: [{ ...reviewing.stages[0], score: 9 }] } : reviewing,
          components: { answers: { status: 'pending' }, examiner_review: updated
            ? { scores: { a: 9 }, reason: '已更新的服务器内容', gap_reviewed: false, raw: 9, final: 9 } : undefined },
        } });
      }
      return route.fulfill({ status: 404 });
    });
    await page.goto('/admin/r2/four/submission_edit');
    const score = page.getByRole('spinbutton');
    const reason = page.getByLabel('评定依据及调整原因');
    await score.fill('6');
    await reason.fill('登录前填写的定位说明');
    await page.getByRole('button', { name: '保存本题评定' }).click();
    await expect(page.getByText(/请在本页用原账号登录/)).toBeVisible();
    await expect(page.locator('body')).not.toContainText('登录前填写的定位说明');
    expect(await page.evaluate(() => JSON.stringify([sessionStorage, localStorage]))).not.toContain('登录前填写的定位说明');
    await page.getByLabel('账号').fill(outcome === 'other' ? 'colleague' : identity.username);
    await page.getByRole('textbox', { name: '密码' }).fill('test');
    await page.getByRole('button', { name: '登录', exact: true }).click();
    await expect(page.getByRole('heading', { name: '审阅', exact: true })).toBeVisible();
    if (outcome === 'same') {
      await expect(page.getByText(/已恢复登录前填写的评定/)).toBeVisible();
      await expect(score).toHaveValue('6');
      await expect(reason).toHaveValue('登录前填写的定位说明');
    } else if (outcome === 'other') {
      await expect(score).toHaveValue('');
      await expect(reason).toHaveValue('');
      await expect(page.locator('.review-resumed')).toHaveCount(0);
    } else {
      if (outcome === 'published') {
        await expect(page.getByText('本题发布成绩 9 分')).toBeVisible();
        await expect(page.getByRole('button', { name: '保存本题评定' })).toHaveCount(0);
      } else {
        await expect(score).toHaveValue('9');
        await expect(reason).toHaveValue('已更新的服务器内容');
      }
      await page.getByText(/查看登录前的草稿/).click();
      await expect(page.getByText('登录前填写的定位说明')).toBeVisible();
    }
    expect(attempts).toBe(1);
  });
}

test('text grading follows a background retry and keeps the examiner draft until explicit adoption', async ({ page }) => {
  let complete = false;
  let modelPosts = 0;
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: identity });
    if (path.endsWith('/suggest')) modelPosts++;
    const attempts = [{ failure: 'CRITERION_SET_MISMATCH' }];
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '阅读', candidate_name: '考生', kind: 'text' },
      revision: complete ? 'second' : 'first', basis: { content_sha256: 'a'.repeat(64) },
      questions: [{ id: 'q1', title: '行为', body: '解释 `lookup("  a  ")` 的结果' }], answers: { q1: '先读取' }, files: [],
      rubric: [{ key: 'q1.m1', group: 'answers', maximum: 10, label: '步骤', answer_id: 'q1' }],
      exam: reviewing,
      components: { answers: complete ? {
        status: 'suggested', attempts: [...attempts, { failure: null }],
        suggestion: { marks: [{ key: 'q1.m1', score: 8, reason: '说明了读取顺序', quote: '先读取' }] },
      } : { status: 'retryable', attempts } },
    } });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/admin/r2/four/submission_edit');
  const score = page.getByRole('spinbutton');
  const reason = page.getByLabel('评定依据及调整原因');
  await expect(page.getByRole('heading', { name: '评分依据' })).toBeVisible();
  expect(await page.locator('.reference-markdown code').first().innerText()).toBe('lookup("  a  ")');
  await score.fill('7');
  await reason.fill('保留我的复核意见');
  await expect(page.getByRole('button', { name: '刷新评分' })).toBeVisible();
  complete = true;
  await expect(page.getByText('AI 评分建议已生成')).toBeVisible({ timeout: 13000 });
  await expect(score).toHaveValue('7');
  await expect(reason).toHaveValue('保留我的复核意见');
  await expect(page.getByRole('button', { name: '刷新评分' })).toHaveCount(0);
  await page.getByText('分项建议、理由与引用').click();
  await expect(page.getByText('说明了读取顺序')).toBeVisible();
  expect(modelPosts).toBe(0);
});

test('background grading unlocks explicit save without replacing the process draft', async ({ page }) => {
  let ready = false;
  let draft;
  let saves = 0;
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: identity });
    if (path.endsWith('/review')) {
      const body = route.request().postDataJSON();
      if (body.process_only) {
        expect(body).toMatchObject({ revision: 'initial', scores: { 'process.total': 7 } });
        draft = body;
        return route.fulfill({ json: draft });
      }
      saves++;
      expect(body).toMatchObject({
        revision: 'ready', scores: { 'process.total': 8 }, reason: '核对记录',
      });
      return route.fulfill({ json: {} });
    }
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '编程', candidate_name: '考生', kind: 'code' },
      revision: ready ? 'ready' : 'initial', questions: [], answers: {}, rubric: [], files: [],
      basis: { content_sha256: 'f'.repeat(64) }, exam: reviewing,
      fixed_answers: ready ? { q1: 7, q2: 8 } : null,
      components: {
        process_review: draft,
        objective: ready ? { status: 'completed', score: 60 } : { status: 'pending' },
        answers: { status: ready ? 'suggested' : 'pending' },
      },
    } });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/admin/r2/four/submission_edit');
  const score = page.getByRole('spinbutton', { name: '过程分' });
  const save = page.getByRole('button', { name: '保存本题评定' });
  const assessment = page.getByRole('link', { name: '考官评定', exact: true });
  await assessment.click();
  await expect(assessment).toHaveAttribute('aria-current', 'location');
  await score.fill('7');
  await page.getByLabel('评定依据及调整原因').fill('核对记录');
  await expect(save).toHaveCount(0);
  await page.getByRole('button', { name: '暂存过程分' }).click();
  await expect(page.getByText('过程分已暂存')).toBeVisible();
  await page.reload();
  await expect(score).toHaveValue('7');
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('核对记录');
  await score.fill('8');
  ready = true;
  await page.getByRole('button', { name: '刷新评分' }).click();
  await expect(save).toBeEnabled();
  await expect(score).toHaveValue('8');
  await score.press('Enter');
  await expect(page.getByText('本题有未保存的修改')).toBeVisible();
  expect(saves).toBe(0);
  await save.click();
  await expect.poll(() => saves).toBe(1);
});

test('an unavailable objective can be retried without turning it into zero and citations open the original lines', async ({ page }) => {
  let recovered = false;
  const short = 'a = 1\r\nb = 2\r\nc = 3  # ' + 'very_long_content'.repeat(15) + '\r\n';
  const large = 'line\n'.repeat(5100) + 'last line';
  const ref = (path, first_line, last_line) => ({ path, first_line, last_line });
  await page.route('**/api/v1/admin/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({ json: identity });
    if (path.endsWith('/evaluate')) {
      recovered = true;
      return route.fulfill({ json: {} });
    }
    if (path.endsWith('/materials')) return route.fulfill({ json: {
      metadata: { title: '封存代码引用', candidate_name: '演练', kind: 'code' }, revision: 'initial',
      questions: [{ id: 'q1', title: '第1问', body: '说明验证依据' }], answers: { q1: '核对了边界' },
      rubric: [{ key: 'q1.check', label: '验证依据' }], basis: {}, exam: reviewing,
      files: [{ path: 'a.py', content: short }, { path: 'b.py', content: large }],
      fixed_answers: { 'q1.check': 10 },
      components: {
        objective: recovered ? { status: 'completed', score: 0 } : { status: 'infrastructure_failed', score: null },
        answers: { status: 'suggested', suggestion: { marks: [{ key: 'q1.check', score: 10, reason: '引用示例',
          evidence: [ref('a.py', 2, 3), ref('b.py', 5101, 5101), ref('a.py', 5, 6), ref('lost.py', 1, 2), ref('x.py', -1, 1)] }] } },
      },
    } });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/admin/r2/four/submission_edit');
  const save = page.getByRole('button', { name: '保存本题评定' });
  await expect(page.getByText(/评测服务未能完成测试/)).toBeVisible();
  await expect(save).toHaveCount(0);
  const processScore = page.getByRole('spinbutton', { name: '过程分' });
  await processScore.fill('0');
  await page.getByLabel('评定依据及调整原因').fill('无过程依据');
  await expect(save).toHaveCount(0);
  await page.getByRole('button', { name: '重试客观评测' }).click();
  await expect(processScore).toHaveValue('0');
  await expect(page.getByLabel('评定依据及调整原因')).toHaveValue('无过程依据');
  await expect(save).toBeEnabled();
  await expect(page.getByText('客观评测 · 0 / 70')).toBeVisible();
  await expect(page.getByRole('button', { name: /客观评测/ })).toHaveCount(0);
  await page.getByText('分项建议、理由与引用').click();
  await expect(page.getByText('引用信息不完整')).toBeVisible();
  await expect(page.getByText(/封存文件不可用/)).toBeVisible();
  const source = page.locator('.review-code');
  const cited = source.locator('[data-cited]');
  await page.getByRole('button', { name: /^a\.py · 第 2/ }).click();
  await expect(source).toBeFocused();
  await expect(cited).toHaveCount(2);
  expect(await source.textContent()).toBe(short);
  await page.getByRole('button', { name: /^b\.py/ }).click();
  await expect(cited).toBeInViewport();
  await expect(cited).toHaveText('last line');
  expect(await source.textContent()).toBe(large);
  await page.getByLabel('查看冻结文件').selectOption('a.py');
  await expect(cited).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  const wrap = page.getByLabel('自动换行');
  await expect(wrap).toBeChecked();
  await expect.poll(() => source.evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
  expect(await source.textContent()).toBe(short);
  await wrap.uncheck();
  expect(await source.evaluate(e => e.scrollWidth - e.clientWidth)).toBeGreaterThan(100);
  await page.getByRole('button', { name: /^a\.py · 第 5/ }).click();
  await expect(page.getByText(/找不到引用行/)).toBeVisible();
  await page.getByRole('button', { name: /^a\.py · 第 2/ }).click();
  await expect(cited.first()).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});
