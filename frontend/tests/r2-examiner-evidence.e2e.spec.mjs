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
