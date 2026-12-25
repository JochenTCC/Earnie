// Keeps browser windows open for a while: node windows.js <seconds> <url...>
const { chromium } = require('playwright');

(async () => {
  const [seconds, ...urls] = process.argv.slice(2);
  const browser = await chromium.launch();
  const errors = [];
  await Promise.all(urls.map(async (url) => {
    const page = await (await browser.newContext({ locale: 'de-DE', viewport: { width: 1280, height: 1500 } })).newPage();
    page.on('pageerror', (e) => errors.push(`${url}: ${e.message}`));
    await page.goto(url);
    if (/cockpit/.test(url)) await page.locator('summary:has-text("Mit Earnie gespart")').click({ timeout: 20000 });
    await page.locator('.js-plotly-plot .main-svg:visible').first().waitFor({ timeout: 40000 });
  }));
  console.log('ready');
  await new Promise((done) => setTimeout(done, seconds * 1000));
  await browser.close();
  if (errors.length) { console.error(errors.join('\n')); process.exit(1); }
})();
