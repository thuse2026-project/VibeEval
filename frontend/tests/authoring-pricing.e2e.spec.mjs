import { expect, test } from '@playwright/test';

const id = 'author_' + 'b'.repeat(32);
const path = '/admin/r2/authoring/' + id + '/studio';
const rate = { version: 'fixture', period: 'off_peak', currency: 'CNY', platform: { input: '2', cached: '0.5', output: '8' } };
const flash = { model: 'deepseek-flash', name: 'DeepSeek Flash', provider: 'deepseek', default_effort: 'none', rate,
  positioning: '经济', efforts: [{ id: 'none', label: '关闭' }, { id: 'high', label: '高' }] };
const helium = { model: 'gemini-helium', name: 'Gemini Helium', provider: 'aihubmix', default_effort: 'low',
  rate: { ...rate, period: 'standard', platform: { input: '11', cached: '0.5', output: '40' } },
  positioning: '长材料', efforts: [{ id: 'minimal', label: '极低' }, { id: 'low', label: '低' }] };
const models = { at: 1, currency: 'CNY', options: [flash, helium], grader: { ...flash, effort: 'none' } };
const q1 = { item_key: 'q1', stage: 'new', status: 'new', revision: 2, kind: 'repository_understanding', title: '阅读排队算法' };
const q2 = { ...q1, item_key: 'q2', title: '读取配置文件' };
const source = { id: 'source-1', origin: 'upload', repository: 'demo/sample', version: '12345678', files: ['queue.py'],
  count: 1, bytes: 100, writable: [], excluded: {}, sha256: 'a'.repeat(64) };
const a = { requests: 19, priced: 19, pending: 0, unknown: 0, estimated: 0, unpriced: 0, gaps: 0,
  reserved_input: 0, reserved_output: 0, amounts: { CNY: '1.4654904' }, input: 712192, cached: 236032, output: 32741,
  reasoning: 0, missing_input: 0, missing_output: 0, missing_cache: 0, missing_reasoning: 0 };
const other = { ...a, requests: 1, priced: 0, unpriced: 1, amounts: {}, missing_cache: 1, input: 1200, cached: 0, output: 41 };
const fees = { settling: false, total: { ...a, by_model: [{ ...a, model: flash.name }, { ...other, model: '型号未确认' }], requests: 20, unpriced: 1, input: 713392, output: 32782, missing_cache: 1 },
  items: { q1: a, q2: other }, details: [
    { ...a, item: 'q1', phase: 'draft', label: '起草', model: 'DeepSeek Flash', effort: '关闭', rate,
      revisions: [{ ...a, revision: 2 }] },
    { ...other, item: 'q2', phase: 'trial', label: '隔离试考 · 答卷评分', model: '未记录型号', rate: null },
  ] };
async function fixture(page, items) {
  const state = { posts: [], fees, choice: { model: flash.model, audit_model: flash.model, version: 7, effort: 'none', available: true } };
  const details = item => ({ ...item, choice: state.choice, automatic: true, job: null, history: [], discussions: [],
    content: { kind: item.kind, goal: item.title, conversation: [], scope: source } });
  await page.route('**/api/**', route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const answer = json => route.fulfill({ json });
    if (path.endsWith('/me')) return answer({ name: '费用测试', username: 'tester', server_time: 100, expires_at: 80100 });
    if (path.endsWith('/studio')) return answer({ id, items, sequence: 7, active: null, models, fees: state.fees });
    if (path.endsWith('/sources')) return answer({ sources: [source] });
    if (path.endsWith('/sources/' + source.id)) return answer(source);
    if (path.endsWith('/preflight')) return answer({ level: 'supported', notes: [] });
    if (path.endsWith('/usage')) return answer({ fees: state.fees, sequence: 8, models });
    if (req.method() === 'POST') {
      const body = req.postDataJSON();
      state.posts.push(body);
      if (path.endsWith('/model')) {
        state.choice = { ...body.choice, audit_model: body.choice.model, version: 8, available: true };
        return answer(details(q1));
      }
      return route.fulfill({ status: 409, json: { detail: '本次测试在发送上游之前结束' } });
    }
    const row = items.find(v => path.endsWith('/drafts/' + v.item_key));
    return row ? answer(details(row)) : route.fulfill({ status: 404, json: {} });
  });
  await page.goto(path);
  return state;
}

test('model-dependent options and explicit source authorization follow the choice into a new draft', async ({ page }) => {
  const state = await fixture(page, []);
  const button = name => page.getByRole('button', { name, exact: true });
  const consent = page.getByRole('checkbox', { name: /我有权/ });
  await expect(page.getByRole('radio', { name: /DeepSeek Flash/ })).toBeChecked();
  await expect(button('关闭')).toHaveAttribute('aria-pressed', 'true');
  await page.getByLabel('考查目标与边界').fill('了解队列行为');
  await button('已有快照').click();
  await page.getByLabel('选择当前账号的快照').selectOption(source.id);
  await page.getByRole('checkbox', { name: /queue.py/ }).check();
  await consent.check();
  await page.getByRole('radio', { name: /Gemini Helium/ }).check();
  await expect(consent).not.toBeChecked();
  await expect(button('关闭')).toHaveCount(0);
  await expect(button('低')).toHaveAttribute('aria-pressed', 'true');
  await expect(button('让 Agent 分析')).toBeDisabled();
  await expect(page.locator('.studio-consent')).toContainText('AIHubMix');
  await consent.check();
  await button('极低').click();
  await page.setViewportSize({ width: 360, height: 780 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
  await button('先保存').click();
  await expect.poll(() => state.posts.length).toBe(1);
  expect(state.posts[0].choice).toEqual({ model: helium.model, effort: 'minimal', allow_aihubmix: true });
  expect(state.posts[0]).not.toHaveProperty('model_version');
});

test('model changes are versioned, per-item prices and incomplete task history survive refresh', async ({ page }) => {
  const state = await fixture(page, [q1, q2]);
  const meter = page.locator('.studio-cost > button');
  await expect(meter).toContainText('¥1.4655');
  await page.locator('.studio-model-picker > button').click();
  const apply = page.getByRole('button', { name: '应用设置' });
  await page.getByRole('radio', { name: /Gemini Helium/ }).check();
  await expect(apply).toBeDisabled();
  await page.getByRole('checkbox', { name: /AIHubMix/ }).check();
  await apply.click();
  await expect(page.locator('.studio-model-picker > button')).toContainText('Gemini Helium');
  expect(state.posts).toEqual([{ choice: { model: helium.model, effort: 'low', allow_aihubmix: true }, model_version: 7, revision: 2 }]);
  await page.reload();
  await expect(page.locator('.studio-model-picker > button')).toContainText('低强度思考');
  await meter.click();
  const panel = page.getByRole('region', { name: '参考费用明细' });
  await expect(panel).toContainText('712,192');
  await expect(panel).not.toContainText('答卷评分');
  await panel.locator('summary').click();
  await expect(panel).toContainText('费率版本 fixture');
  await expect(panel.getByText('发起于第 2 版')).toBeVisible();
  await panel.getByRole('button', { name: '整个任务' }).click();
  await panel.getByText('按模型汇总', { exact: true }).click();
  const totals = panel.locator('.studio-model-totals .studio-fee-line > summary');
  await expect(totals.first()).toContainText('DeepSeek Flash');
  await expect(totals.first()).toContainText('19 次');
  await expect(totals.last()).toContainText('待核对');
  await panel.getByText('按模型汇总', { exact: true }).click();
  const questions = panel.locator('.studio-fee-item > summary');
  await expect(questions).toHaveCount(2);
  await expect(questions.first()).toContainText('Q1 · 阅读排队算法');
  await expect(questions.first()).toContainText('¥1.4655');
  await expect(questions.last()).toContainText('待核对');
  const trial = panel.getByText('隔离试考 · 答卷评分');
  await expect(trial).not.toBeVisible();
  await questions.last().click();
  await expect(trial).toBeVisible();
  await expect(panel).toContainText('1 次缺少历史单价');
  await page.setViewportSize({ width: 800, height: 670 });
  for (const popover of ['.studio-fees', '.studio-model-pop']) {
    if (popover === '.studio-model-pop') {
      await page.keyboard.press('Escape');
      await page.locator('.studio-model-picker > button').click();
    }
    await expect(page.locator(popover)).toBeVisible();
    const bounds = await page.locator(popover).boundingBox();
    expect(bounds.y).toBeGreaterThanOrEqual(0);
    expect(bounds.y + bounds.height).toBeLessThanOrEqual(670);
  }
  await page.keyboard.press('Escape');
  await page.getByLabel('切换本次任务的题目').selectOption('q2');
  await expect(meter).toContainText('待核对');
  await page.setViewportSize({ width: 360, height: 780 });
  await meter.click();
  await expect(panel).toContainText('未记录型号');
  await expect(panel).not.toContainText('¥0.00');
  expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360);
});

test('reservations, settlement after interruption and partial cache data never appear as a zero charge', async ({ page }) => {
  const state = await fixture(page, [q1]);
  const meter = page.locator('.studio-cost > button');
  const panel = page.getByRole('region', { name: '参考费用明细' });
  const set = row => {
    state.fees = { items: { q1: row }, total: row, details: [
      { ...row, phase: 'plan', item: 'q1', label: '需求沟通', model: helium.name, effort: '中', rate: helium.rate },
    ] };
  };
  await expect(meter).toContainText('¥1.4655');
  const zero = { ...a, requests: 1, priced: 0, input: 0, output: 0, cached: 0, amounts: {} };
  set({ ...zero, pending: 1, reserved_input: 6900, reserved_output: 8192 });
  await meter.click();
  await expect(panel).toContainText('等待用量');
  await expect(panel).toContainText('预留上限为输入 6,900、输出 8,192');
  await expect(meter).not.toContainText('¥');
  set({ ...zero, unknown: 1, missing_input: 1, missing_output: 1, missing_cache: 1, missing_reasoning: 1,
    unresolved_input: 6900, unresolved_output: 8192 });
  await page.reload();
  await expect(meter).toContainText('待核对');
  await meter.click();
  await expect(panel).toContainText('任务预算仍预留输入 6,900、输出 8,192');
  await expect(panel).not.toContainText('¥0.00');
  set({ ...zero, priced: 1, estimated: 1, input: 1000, output: 40, reasoning: 20, missing_cache: 1,
    amounts: { CNY: '0.0126' } });
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(meter.locator('strong')).toHaveText('¥0.0126');
  await expect(panel.locator('.studio-fee-top strong')).toHaveText('¥0.0126');
  await expect(panel).toContainText('1 次缺少缓存明细');
  await expect(panel).not.toContainText('待核对');
  await expect(panel).not.toContainText('预算仍预留');
  await expect(panel).toContainText('中强度思考');
  await expect(panel).not.toContainText('已核实参考费用');
});

test('one phase spanning tariffs distinguishes rates, periods and request times without repricing', async ({ page }) => {
  const state = await fixture(page, [q1]);
  const meter = page.locator('.studio-cost > button');
  await expect(meter).toContainText('¥1.4655');
  const record = { ...fees.details[0], requests: 1, priced: 1, revisions: [], first_at: 1797855180, input: 10000,
    cached: 2000, output: 1500, amounts: { CNY: '0.01755' },
    rate: { ...rate, platform: { input: '1.25', cached: '0.025', output: '5' } } };
  const records = [
    record,
    { ...record, first_at: record.first_at + 30, cached: 0, amounts: { CNY: '0.0176' },
      rate: { ...rate, version: 'next', platform: { input: '1.1', cached: '0.022', output: '4.4' } } },
    { ...record, first_at: record.first_at + 72000, cached: 0, output: 0, rate: { ...rate, period: 'peak' }, amounts: { CNY: '0.02' } },
  ];
  const total = { ...a, requests: 3, priced: 3, input: 30000, cached: 2000, output: 3000, amounts: { CNY: '0.05515' } };
  state.fees = { total, items: { q1: total }, details: records };
  await meter.click();
  const panel = page.locator('.studio-fees');
  await expect(panel.locator('.studio-fee-top strong')).toHaveText('¥0.0552');
  const rows = panel.locator('.studio-fee-line > summary');
  await expect(rows.nth(0)).toContainText('起草 · 费率 1');
  await expect(rows.nth(1)).toContainText('起草 · 费率 2');
  await expect(rows.nth(2)).toContainText('起草 · 高峰价');
  await rows.nth(1).click();
  await expect(panel.getByText(/调用时间.*20:13:30.*北京时间/)).toBeVisible();
  await expect(panel.getByText(/费率版本 next/)).toBeVisible();
});
