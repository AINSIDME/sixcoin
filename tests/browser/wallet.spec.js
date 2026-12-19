// Real-browser CI coverage for docs/wallet.html: create a hybrid wallet,
// fund it from an isolated local node, send to a plain address and to a
// second wallet's real p2pkh_hybrid descriptor, confirm, and exercise the
// classical-wallet migration path. Ported from the manual scripted pass
// recorded in docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md so the
// same checks run on every push/PR instead of only when run by hand.
import { test, expect } from '@playwright/test';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';

const PROD_API_HOST = 'https://35-253-143-175.sslip.io';

let harnessProcess;
let ports; // { rpc_port, api_port, control_port, miner_address, tip_height }

test.beforeAll(async () => {
  harnessProcess = spawn('python', ['server_harness.py', '4173'], {
    cwd: new URL('.', import.meta.url).pathname.replace(/^\/([A-Za-z]):/, '$1:'),
  });
  ports = await new Promise((resolve, reject) => {
    const rl = createInterface({ input: harnessProcess.stdout });
    const timer = setTimeout(() => reject(new Error('server_harness.py did not print its connection line within 20s')), 20_000);
    rl.once('line', (line) => {
      clearTimeout(timer);
      resolve(JSON.parse(line));
    });
    harnessProcess.stderr.on('data', (d) => process.stderr.write(`[server_harness] ${d}`));
    harnessProcess.on('error', reject);
  });
});

test.afterAll(async () => {
  harnessProcess?.kill();
});

async function control(path) {
  const res = await fetch(`http://127.0.0.1:${ports.control_port}${path}`);
  return res.json();
}

// route.continue() refuses a replacement URL with a different protocol (the
// page's hardcoded PUBLIC_API is https://, the local harness is plain
// http://), so this forwards the request itself and fulfills the route with
// that real response instead of re-navigating the browser's network stack.
async function redirectToLocalApi(route) {
  const req = route.request();
  const url = req.url().replace(PROD_API_HOST, `http://127.0.0.1:${ports.api_port}`);
  try {
    const init = { method: req.method(), headers: req.headers() };
    if (req.method() !== 'GET' && req.method() !== 'HEAD') init.body = req.postData();
    const res = await fetch(url, init);
    const body = Buffer.from(await res.arrayBuffer());
    const headers = Object.fromEntries(res.headers.entries());
    delete headers['content-encoding'];
    delete headers['content-length'];
    await route.fulfill({ status: res.status, headers, body });
  } catch (e) {
    await route.fulfill({ status: 502, contentType: 'application/json', body: JSON.stringify({ error: String(e) }) });
  }
}

test('create, fund, send and receive a hybrid post-quantum wallet end to end', async ({ page }) => {
  await page.route(`${PROD_API_HOST}/**`, redirectToLocalApi);
  await page.goto('/wallet.html');

  // 1. Create a new hybrid wallet (the default protection mode).
  await page.waitForSelector('#start-create:not([disabled])', { timeout: 15_000 });
  await page.click('#start-create');
  await page.waitForSelector('#step-password:not([hidden])');
  await expect(page.locator('#pq-mode-hybrid')).toHaveAttribute('aria-pressed', 'true');
  await page.fill('#wallet-name', 'CI test wallet');
  await page.click('#confirm-password');
  await page.waitForSelector('#wallet-output:not([hidden])', { timeout: 15_000 });

  const address = await page.inputValue('#address');
  expect(address.length).toBeGreaterThan(20);
  const hybridDescriptor = await page.inputValue('#hybrid-descriptor');
  expect(hybridDescriptor.startsWith('sixc-hybrid:1:')).toBe(true);
  const walletJson = JSON.parse(await page.inputValue('#wallet-json'));
  expect(Object.keys(walletJson.pq_keys || {}).length).toBe(1);

  // 2. Fund the address from the local test node.
  await control(`/fund?address=${encodeURIComponent(address)}&blocks=3`);

  // 3. Refresh balance in the browser and confirm it shows up.
  await page.click('#refresh-balance');
  await page.waitForFunction(() => {
    const el = document.getElementById('balance-total');
    return el && el.textContent.trim() !== '—' && el.textContent.trim() !== '' && el.textContent.trim() !== '0 SIXC';
  }, { timeout: 15_000 });
  const protectionStatus = await page.textContent('#protection-verify-status');
  expect(protectionStatus).toBeTruthy();

  // 4. Send to a plain classical destination address.
  const dest1 = (await control('/newaddress')).address;
  await page.fill('#send-to', dest1);
  await page.fill('#send-amount', '10.5');
  await page.click('#send-review');
  await page.waitForSelector('#send-confirm-box:not([hidden])', { timeout: 5_000 });
  await page.click('#send-confirm');
  await page.waitForFunction(() => /Txid/.test(document.getElementById('send-result-status')?.textContent || ''), { timeout: 15_000 });
  const sendResultStatus1 = await page.textContent('#send-result-status');
  expect(sendResultStatus1).toMatch(/Txid/);

  // 5. Mine a confirming block and watch the polling pick it up.
  await control('/mine?blocks=1');
  await page.waitForFunction(() => /confirmado en el bloque/.test(document.getElementById('send-result-status')?.textContent || ''), { timeout: 20_000 });

  // 6. Send to a SECOND, independent wallet's real hybrid descriptor --
  //    exercises the genuinely p2pkh_hybrid-bound destination path.
  const page2 = await page.context().newPage();
  await page2.route(`${PROD_API_HOST}/**`, redirectToLocalApi);
  await page2.goto(page.url());
  await page2.waitForSelector('#start-create:not([disabled])', { timeout: 15_000 });
  await page2.click('#start-create');
  await page2.waitForSelector('#step-password:not([hidden])');
  await page2.click('#confirm-password');
  await page2.waitForSelector('#wallet-output:not([hidden])', { timeout: 15_000 });
  const descriptor2 = await page2.inputValue('#hybrid-descriptor');
  expect(descriptor2.startsWith('sixc-hybrid:1:')).toBe(true);

  await page.fill('#send-to', descriptor2);
  await page.fill('#send-amount', '2.25');
  await page.click('#send-review');
  await page.waitForSelector('#send-confirm-box:not([hidden])', { timeout: 5_000 });
  const resultTextBeforeSend2 = await page.textContent('#send-result-status');
  await page.click('#send-confirm');
  await page.waitForFunction((prev) => {
    const el = document.getElementById('send-result-status');
    return el && /Txid/.test(el.textContent) && el.textContent !== prev;
  }, resultTextBeforeSend2, { timeout: 15_000 });

  await control('/mine?blocks=1');
  await page2.click('#refresh-balance');
  await page2.waitForFunction(() => {
    const el = document.getElementById('balance-total');
    return el && el.textContent.trim() !== '—' && el.textContent.trim() !== '' && el.textContent.trim() !== '0 SIXC';
  }, { timeout: 15_000 });
  const secondWalletProtectionStatus = await page2.textContent('#protection-verify-status');
  expect(secondWalletProtectionStatus).toBeTruthy();
  await page2.close();

  // 7. Negative case: an unaffordable amount is caught client-side.
  await page.fill('#send-to', dest1);
  await page.fill('#send-amount', '999999999');
  await page.click('#send-review');
  const oversizedSendPreviewError = await page.textContent('#send-preview');
  expect(oversizedSendPreviewError).toBeTruthy();

  // 8. Negative case: a malformed destination is caught client-side.
  await page.fill('#send-to', 'not-a-real-address');
  await page.fill('#send-amount', '1');
  await page.click('#send-review');
  const badDestinationError = await page.textContent('#send-preview');
  expect(badDestinationError).toBeTruthy();
});

test('a classical-only wallet shows the migration prompt and can add a PQ key without changing its address', async ({ page }) => {
  await page.route(`${PROD_API_HOST}/**`, redirectToLocalApi);
  await page.goto('/wallet.html');

  await page.waitForSelector('#start-create:not([disabled])', { timeout: 15_000 });
  await page.click('#start-create');
  await page.waitForSelector('#step-password:not([hidden])');
  await page.click('#pq-mode-classic');
  await expect(page.locator('#pq-risk-notice')).not.toHaveAttribute('hidden', '');
  await page.click('#confirm-password');
  await page.waitForSelector('#wallet-output:not([hidden])', { timeout: 15_000 });

  const classicAddress = await page.inputValue('#address');
  await expect(page.locator('#pq-migration-box')).not.toHaveAttribute('hidden', '');
  await expect(page.locator('#send-review')).toBeDisabled();

  await control(`/fund?address=${encodeURIComponent(classicAddress)}&blocks=2`);
  await page.click('#refresh-balance');
  await page.waitForFunction(() => {
    const el = document.getElementById('balance-total');
    return el && el.textContent.trim() !== '—' && el.textContent.trim() !== '' && el.textContent.trim() !== '0 SIXC';
  }, { timeout: 15_000 });

  // Add the PQ key -- must not change the address.
  await page.click('#add-pq-key');
  await page.waitForSelector('#step-password:not([hidden])');
  await page.click('#confirm-password');
  await page.waitForSelector('#wallet-output:not([hidden])', { timeout: 15_000 });
  expect(await page.inputValue('#address')).toBe(classicAddress);
  expect((await page.inputValue('#hybrid-descriptor')).startsWith('sixc-hybrid:1:')).toBe(true);
  await expect(page.locator('#send-review')).toBeEnabled();

  const dest = (await control('/newaddress')).address;
  await page.fill('#send-to', dest);
  await page.fill('#send-amount', '1');
  await page.click('#send-review');
  await page.waitForSelector('#send-confirm-box:not([hidden])', { timeout: 5_000 });
  await page.click('#send-confirm');
  await page.waitForFunction(() => /Txid/.test(document.getElementById('send-result-status')?.textContent || ''), { timeout: 15_000 });
  const status = await page.textContent('#send-result-status');
  expect(status).toMatch(/Txid/);
});
