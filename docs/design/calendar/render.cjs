// Draws the calendar mockups (mockups.html) into the four pictures next to it.
// Run from anywhere: node docs/design/calendar/render.cjs   (needs Playwright with Chromium and the internet for the fonts)
const { chromium } = require('playwright');
const path = require('path');
const shots = { A: '1_week.png', B: '2_month.png', C: '3_phone_today_and_add.png', D: '4_timetable_setup.png' };
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1500, height: 1000 }, deviceScaleFactor: 2 });
  p.on('pageerror', (e) => console.log('page error:', e.message));
  await p.goto('file://' + path.join(__dirname, 'mockups.html'));
  await p.evaluate(() => document.fonts.ready);
  await p.waitForTimeout(800);
  for (const [id, file] of Object.entries(shots)) await p.locator('#' + id).screenshot({ path: path.join(__dirname, file) });
  await b.close();
  console.log('drawn:', Object.values(shots).join(', '));
})();
