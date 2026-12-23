// Run with node tests/entry-smoke.mjs after building dist.
import { chromium } from '@playwright/test';
import assert from 'node:assert/strict';
import path from 'node:path';

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  for (const width of [390, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 800 } });
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname.startsWith('/api/')) return route.fulfill({ status: 401, json: { detail: '未登录' } });
      const file = url.pathname.startsWith('/assets/') || url.pathname === '/favicon.svg'
        ? url.pathname.slice(1) : 'index.html';
      return route.fulfill({ path: path.resolve('dist', file) });
    });
    await page.goto('https://vibeeval.test/');
    for (const role of ['welcome', 'candidate', 'examiner']) {
      if (role === 'candidate') {
        await page.getByRole('link', { name: '考生入口' }).click();
        await page.locator('#entry-token').waitFor();
      } else if (role === 'examiner') {
        await page.getByRole('link', { name: '考官登录' }).click();
        await page.locator('#username').waitFor();
      }
      const icon = page.locator('header img[src^="/favicon.svg"]').first();
      await icon.waitFor();
      assert.equal(await icon.getAttribute('src'), await page.locator('link[rel="icon"]').getAttribute('href'));
      assert.equal(await icon.evaluate(async img => { await img.decode(); return img.naturalWidth; }), 192);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      console.log(width, role, 'ok');
    }
    await page.close();
  }
} finally {
  await browser.close();
}
