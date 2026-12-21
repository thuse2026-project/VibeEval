import { expect, test } from '@playwright/test';

const task = 'author_' + 'a'.repeat(32);
const sha = 'a'.repeat(40);
const repository = 'demo/sample';
const dummy = 'ghp_' + 'x'.repeat(36);

async function openSetup(page, deny = false) {
  const requests = [];
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/me')) return route.fulfill({
      json: { name: '测试考官', username: 'tester', server_time: 100, expires_at: 80100 },
    });
    if (path.endsWith('/studio')) return route.fulfill({ json: { id: task, items: [], sequence: 0, active: null } });
    if (path.endsWith('/sources')) return route.fulfill({ json: { sources: [] } });
    if (!path.endsWith('/github')) return route.fulfill({ status: 404, json: {} });
    const body = route.request().postDataJSON();
    requests.push(body);
    if (deny) return route.fulfill({ status: 422, json: { detail: 'GitHub 拒绝访问' } });
    return route.fulfill({ json: {
      id: 'source_' + requests.length, repository, version: body.ref, origin: 'github',
      count: 1, bytes: 100, files: ['core.py'], excluded: {}, sha256: 'b'.repeat(64), created_at: 100,
    } });
  });
  await page.goto('/admin/r2/authoring/' + task + '/studio');
  await page.getByLabel('GitHub 仓库', { exact: true }).fill(repository);
  return requests;
}

const button = (page, name) => page.getByRole('button', { name, exact: true });
const branch = page => page.getByLabel('分支、标签或提交号');
const secret = page => page.locator('input[type=password]');

test('公开读取第一次就只提交仓库和版本，允许留空或使用与用户名相同的分支名', async ({ page }) => {
  const requests = await openSetup(page);
  await expect(secret(page)).toHaveCount(0);
  await expect(branch(page)).toHaveValue('');
  await expect(branch(page)).toHaveAttribute('autocomplete', 'off');
  for (const ref of [sha, '', 'tester']) {
    await branch(page).fill(ref);
    await button(page, '读取固定版本').click();
    await expect(page.getByText('1 个可用文件', { exact: false })).toBeVisible();
  }
  expect(requests).toEqual([sha, 'HEAD', 'tester'].map(ref => ({ repository, ref })));
});

test('显式私有授权拒绝普通密码，只使用一次令牌，失败后不静默改为匿名', async ({ page }) => {
  const requests = await openSetup(page, true);
  await button(page, '私有仓库授权').click();
  await expect(secret(page)).toHaveAttribute('autocomplete', 'new-password');
  await secret(page).fill('a_password_for_the_local_examiner');
  await button(page, '使用令牌读取固定版本').click();
  await expect(page.getByText(/不能填写登录密码/)).toBeVisible();
  await expect(secret(page)).toHaveValue('');
  expect(requests).toEqual([]);
  await secret(page).fill(dummy);
  await button(page, '使用令牌读取固定版本').click();
  await expect(page.getByText(/GitHub 拒绝访问/)).toBeVisible();
  await expect(secret(page)).toHaveValue('');
  expect(requests).toEqual([{ repository, ref: 'HEAD', token: dummy }]);
  await secret(page).fill(dummy);
  await button(page, '收起私有仓库授权').click();
  await expect(secret(page)).toHaveCount(0);
  await button(page, '读取固定版本').click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1]).toEqual({ repository, ref: 'HEAD' });
});

test('仓库、版本或来源改变后不沿用之前的授权', async ({ page }) => {
  const requests = await openSetup(page);
  for (const change of [
    () => branch(page).fill(sha),
    () => page.getByLabel('GitHub 仓库', { exact: true }).fill('another/sample'),
    () => button(page, '上传源码 ZIP').click(),
  ]) {
    await button(page, '私有仓库授权').click();
    await secret(page).fill(dummy);
    await change();
    await expect(secret(page)).toHaveCount(0);
  }
  await button(page, 'GitHub').click();
  await button(page, '读取固定版本').click();
  await expect(page.getByText('1 个可用文件', { exact: false })).toBeVisible();
  expect(requests).toEqual([{ repository: 'another/sample', ref: sha }]);
});

test('历史修复的缺陷版本和修复对照单独授权', async ({ page }) => {
  const requests = await openSetup(page);
  await page.getByRole('radio', { name: /历史 Bug 修复/ }).check();
  await branch(page).fill(sha);
  await button(page, '私有仓库授权').click();
  await secret(page).fill(dummy);
  await button(page, '使用令牌读取固定版本').click();
  const fix = page.getByLabel('修复提交号');
  await fix.fill('fix-1');
  await expect(secret(page)).toHaveCount(0);
  await button(page, '私有仓库授权').click();
  await secret(page).fill(dummy);
  await button(page, '读取修复对照').click();
  await expect(button(page, '修复对照的私有授权')).toBeEnabled();
  await button(page, '收起私有仓库授权').click();
  await fix.fill('fix-2');
  await button(page, '修复对照的私有授权').click();
  await secret(page).fill('github_pat_' + 'y'.repeat(48));
  await button(page, '使用令牌读取修复对照').click();
  await expect(secret(page)).toHaveCount(0);
  expect(requests).toEqual([
    { repository, ref: sha, token: dummy },
    { repository, ref: 'fix-1' },
    { repository, ref: 'fix-2', token: 'github_pat_' + 'y'.repeat(48) },
  ]);
});
