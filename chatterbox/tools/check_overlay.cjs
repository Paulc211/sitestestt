// Renders /overlay in headless Chromium with a transparent background, makes the room talk through
// an authenticated control socket, and reports pixel alpha at the corners (must be 0) and inside a
// card (must be opaque). Used by tests/test_overlay.py and the milestone live check.
//   node tools/check_overlay.cjs out.png
const { chromium } = require('playwright');
const { PNG } = require('pngjs');
const fs = require('fs');
const BASE = 'http://127.0.0.1:8711';
(async () => {
  const out = process.argv[2] || 'overlay.png';
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.goto(`${BASE}/overlay?ttl=120`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(500);
  // Make sure a session is live, then say something that always gets a reply.
  const token = (await (await page.request.get(`${BASE}/api/token`)).json()).token;
  const H = { 'X-Chatterbox-Token': token, 'content-type': 'application/json' };
  const s = await (await page.request.get(`${BASE}/api/session`)).json();
  if (s.state === 'none') await page.request.post(`${BASE}/api/session/start`, { headers: H, data: {} });
  if (s.state === 'paused') await page.request.post(`${BASE}/api/session/resume`, { headers: H });
  await page.evaluate(({ base, token }) => new Promise((resolve) => {
    const ws = new WebSocket(base.replace('http', 'ws') + '/ws');
    ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token }));
    ws.onmessage = (m) => {
      const e = JSON.parse(m.data);
      if (e.type === 'auth') { ws.send(JSON.stringify({ type: 'say', text: 'NO WAY I crashed into the wall again' })); }
      if (e.type === 'chat.message') { ws.close(); resolve(null); }
    };
    setTimeout(() => resolve(null), 8000);
  }), { base: BASE, token });
  await page.waitForTimeout(800);
  const messages = await page.locator('.msg').count();
  await page.screenshot({ path: out, omitBackground: true });
  const png = PNG.sync.read(fs.readFileSync(out));
  const alpha = (x, y) => png.data[(y * png.width + x) * 4 + 3];
  const corner_alpha = [alpha(2, 2), alpha(png.width - 3, 2), alpha(png.width - 3, png.height - 3), alpha(2, 2)];
  const box = messages ? await page.locator('.msg').last().boundingBox() : null;
  const card_alpha = box ? alpha(Math.round(box.x + box.width / 2), Math.round(box.y + box.height / 2)) : 0;
  console.log(JSON.stringify({ messages, corner_alpha, card_alpha, console_errors: errors }));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
