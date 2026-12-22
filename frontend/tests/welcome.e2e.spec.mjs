import { test, expect } from '@playwright/test';

test('return to role selection after recovery or connection error', async ({ page }) => {
  let recovered = false;
  await page.route('**/api/v1/sessions/current', route => route.fulfill(recovered
    ? { json: { status: 'admitted', candidate: { id: '1', name: '甲' }, session_id: 'fixture',
        exam_info: { title: '测试', duration_minutes: 60 }, started_at: null, deadline_at: null } }
    : { status: 503, json: { detail: '连接中断' } }));
  for (const heading of ['无法恢复会话', '已入场，甲']) {
    await page.goto('/entry?mode=r2');
    await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    await page.getByRole('link', { name: '返回身份选择' }).click();
    await expect(page.getByRole('link', { name: /考官入口/ })).toBeVisible();
    recovered = true;
  }
});

for (const width of [375, 768, 1440]) {
  test('role selection and direct links at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    const calls = [];
    await page.route('**/api/**', route => {
      calls.push(new URL(route.request().url()).pathname);
      return route.fulfill({ status: 401, json: { detail: '请登录' } });
    });
    await page.goto('/');
    const role = name => page.getByRole('link', { name });
    await expect(role(/考官入口/)).toBeInViewport();
    await expect(role(/考生入口/)).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    await page.getByRole('button', { name: '使用说明' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
    expect(calls).toEqual([]);
    await role(/考官入口/).click();
    await expect(page).toHaveURL(/\/admin\/r2$/);
    await expect(page.getByLabel('账号', { exact: true })).toBeVisible();
    await role(/返回身份选择/).click();
    await role(/考生入口/).click();
    await expect(page).toHaveURL(/\/entry\?mode=r2$/);
    await expect(page.getByLabel('入场凭证')).toBeVisible();
    await role(/返回身份选择/).click();
    await expect(role(/考生入口/)).toBeVisible();
    await page.goto('/?mode=r2');
    await expect(page.getByLabel('入场凭证')).toBeVisible();
    expect(calls.every(path => ['/api/v1/admin/me', '/api/v1/sessions/current'].includes(path))).toBe(true);
  });
}

test('one appearance persists across the role selector, examiner and candidate entry', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route('**/api/**', route => route.fulfill({ status: 401, json: { detail: '请登录' } }));
  await page.goto('/');
  await page.getByRole('button', { name: '设置', exact: true }).click();
  for (const theme of ['cool', 'warm', 'mint', 'graphite']) {
    await page.getByLabel('界面主题').selectOption(theme);
    await expect(page.locator('[data-candidate-theme]')).toHaveAttribute('data-candidate-theme', theme);
  }
  await page.getByLabel('字体大小').selectOption('large');
  await page.keyboard.press('Escape');
  await page.getByRole('link', { name: /考官入口/ }).click();
  await expect(page.getByLabel('账号', { exact: true })).toBeVisible();
  await expect(page.locator('[data-candidate-theme]')).toHaveAttribute('data-candidate-theme', 'graphite');
  await page.getByRole('link', { name: '返回身份选择' }).click();
  await page.getByRole('link', { name: /考生入口/ }).click();
  await expect(page.getByLabel('入场凭证')).toBeVisible();
  await expect(page.locator('[data-candidate-theme]')).toHaveAttribute('data-candidate-theme', 'graphite');
  await page.reload();
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await expect(page.getByLabel('字体大小')).toHaveValue('large');
  await page.getByLabel('界面主题').selectOption('mint');
  await page.goto('/workspace');
  await expect(page.locator('[data-legacy-workspace]')).toHaveAttribute('data-candidate-theme', 'mint');
  await expect(page.getByRole('button', { name: '设置', exact: true })).toBeVisible();
});
