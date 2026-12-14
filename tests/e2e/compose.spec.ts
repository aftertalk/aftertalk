// The end-to-end test (item 80): a fresh install, from /setup to a processed call, in a real browser
// against the running compose services.
//
//   docker compose -f docker-compose.dev.yml up -d --build --wait
//   pnpm test:e2e
//
// It needs a database without users, because /setup exists only until the first user is created.
// Until the engine pipeline is wired in (phase 4) the engine answers every job with
// tests/fixtures/fixed-result.json, so the checks below read their expected values from that file.
// Still to add in phase 4: the sample call in place of the generated file, the fake providers, and
// the check that "Process again" reports the transcribe step as cached.
import { execSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';
import { TOTP } from 'otpauth';

// The command that reaches the compose project, for reading the web container's log.
const COMPOSE = process.env.E2E_COMPOSE ?? 'docker compose -f docker-compose.dev.yml';

const OWNER = { name: 'E2E Owner', email: 'owner@e2e.test', password: 'e2e-Owner-password-1' };

type FixedResult = {
  transcript: { words: { start_ms: number }[] };
  pii_ranges: { token: string }[];
  analyses: { kind: string; quotes?: { start_word: number | null }[] }[];
};
const fixed = JSON.parse(
  readFileSync(path.join(__dirname, '..', 'fixtures', 'fixed-result.json'), 'utf8')
) as FixedResult;

/** The token web prints while no user exists. The newest line wins: web prints one per start. */
function setupToken(): string {
  const log = execSync(`${COMPOSE} logs --no-color web`, { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
  const found = [...log.matchAll(/enter this setup token: ([A-Za-z0-9_-]+)/g)].pop();
  if (!found) throw new Error('No setup token in the web log. The test needs a database without users.');
  return found[1];
}

/** How many jobs have completed, read straight from Postgres. */
function completedJobs(): number {
  const sql = "select count(*) from app.jobs where status = 'completed'";
  const out = execSync(`${COMPOSE} exec -T postgres psql -U aftertalk -d aftertalk -Atc "${sql}"`, {
    encoding: 'utf8',
  });
  return Number(out.trim());
}

/** 25 seconds of silence, two channels, 8 kHz, 16 bit: a real file the browser can seek in. */
function silentWav(seconds = 25): Buffer {
  const rate = 8000;
  const channels = 2;
  const data = Buffer.alloc(seconds * rate * channels * 2);
  const header = Buffer.alloc(44);
  header.write('RIFF', 0);
  header.writeUInt32LE(36 + data.length, 4);
  header.write('WAVEfmt ', 8);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20);
  header.writeUInt16LE(channels, 22);
  header.writeUInt32LE(rate, 24);
  header.writeUInt32LE(rate * channels * 2, 28);
  header.writeUInt16LE(channels * 2, 32);
  header.writeUInt16LE(16, 34);
  header.write('data', 36);
  header.writeUInt32LE(data.length, 40);
  return Buffer.concat([header, data]);
}

async function addConnection(page: Page, name: string, kind: string) {
  await page.getByRole('button', { name: 'Add connection' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill(name);
  await dialog.locator('#providerKind').click();
  await page.getByRole('option', { name: kind }).click();
  // No server answers at this address. The stub engine never contacts a provider; web only asks it
  // for model names, and treats a failure as "no suggestions".
  await dialog.getByLabel('Base URL').fill('http://providers.e2e.test/v1');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText(name, { exact: true })).toBeVisible();
}

async function chooseProvider(page: Page, slot: string, connection: string, model: string) {
  await page.getByRole('combobox', { name: slot }).click();
  await page.getByRole('option', { name: connection }).click();
  // The row of this slot: the nearest block that holds the trigger and its "Saved" note.
  const row = page.getByRole('combobox', { name: slot }).locator('xpath=ancestor::div[.//*[@role="status"]][1]');
  const input = row.locator('input');
  await input.fill(model);
  await input.blur();
  // The save waits behind the model-name lookup, which gives up after 5 seconds.
  await expect(row.getByRole('status')).toHaveText('Saved', { timeout: 20_000 });
}

test('a fresh install processes a call from setup to "Process again"', async ({ page }) => {
  // 1. The owner account, with the token from the web log.
  await page.goto('/setup');
  await page.getByLabel('Setup token').fill(setupToken());
  await page.getByLabel('Full name').fill(OWNER.name);
  await page.getByLabel('Email').fill(OWNER.email);
  await page.getByLabel('Password').fill(OWNER.password);
  await page.getByRole('button', { name: 'Create account' }).click();

  // 2. Two-factor sign-in: the code is computed from the secret the page shows.
  await page.waitForURL(/\/setup-2fa/);
  await page.getByLabel('Password').fill(OWNER.password);
  await page.getByRole('button', { name: 'Continue' }).click();
  const secret = (await page.getByTestId('totp-secret').innerText()).trim();
  await page.getByLabel('Authentication code').fill(new TOTP({ secret }).generate());
  await page.getByRole('button', { name: 'Verify and continue' }).click();

  // 3. A speech and a language-model connection for the organisation.
  await page.waitForURL(/\/organization\/[0-9a-f-]+\/providers/);
  await addConnection(page, 'E2E speech', 'Speech to text');
  await addConnection(page, 'E2E model', 'Language model');

  // 4. The first project picks them. Its roles, template and categories come from /setup, so the
  //    upload gate opens.
  await page.goto('/');
  await page.waitForURL(/\/[0-9a-f-]{36}\//);
  const projectId = new URL(page.url()).pathname.split('/')[1];
  await page.goto(`/${projectId}/configure?tab=providers`);
  await chooseProvider(page, 'Speech to text', 'E2E speech', 'speech-e2e');
  await chooseProvider(page, 'Language model', 'E2E model', 'model-e2e');

  // 5. Upload one recording and open its call.
  await page.goto(`/${projectId}/upload`);
  // The picker is set again until the page has started listening to it. A second file is never
  // added: the queue appends whatever it is given.
  const queue = page.getByRole('heading', { name: 'Upload queue' });
  await expect(async () => {
    if (!(await queue.isVisible())) {
      await page
        .getByLabel('Choose recordings')
        .setInputFiles({ name: 'e2e-call.wav', mimeType: 'audio/wav', buffer: silentWav() });
    }
    await expect(queue).toBeVisible({ timeout: 5000 });
  }).toPass({ timeout: 60_000 });
  await page.getByRole('button', { name: 'Upload 1 recording' }).click();
  await page.getByRole('link', { name: 'Go to calls' }).click();
  await page.waitForURL(new RegExp(`/${projectId}/calls$`));
  await page
    .getByRole('link', { name: /e2e-call/ })
    .first()
    .click();
  await page.waitForURL(new RegExp(`/${projectId}/calls/[0-9a-f-]{36}`));

  // 6. The engine's result arrives: the status, and a transcript that shows tokens, not names.
  await expect(async () => {
    await page.reload();
    await expect(page.getByText('Completed', { exact: true })).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 120_000 });
  for (const range of fixed.pii_ranges) {
    await expect(page.getByText(range.token).first()).toBeVisible();
  }

  // 7. A quote moves the player to the quote's first word and plays from there.
  const quote = fixed.analyses.flatMap((a) => a.quotes ?? []).find((q) => q.start_word !== null)!;
  const startSeconds = fixed.transcript.words[quote.start_word!].start_ms / 1000;
  // The label's time, rounded as the app's clock rounds it.
  const whole = Math.round(startSeconds);
  const clock = `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
  const audio = page.waitForResponse((r) => /\/api\/calls\/[0-9a-f-]+\/audio/.test(r.url()) && r.status() < 300);
  await page
    .getByRole('button', { name: `Play from ${clock}`, exact: true })
    .first()
    .click();
  // The file is fetched only now, and the position moving on shows it really plays.
  await audio;
  const position = () => page.getByRole('slider').first().getAttribute('aria-valuenow').then(Number);
  await expect.poll(position, { timeout: 15_000 }).toBeGreaterThan(startSeconds + 0.5);
  // Playing on from the quote, not from somewhere later in the file.
  expect(await position()).toBeLessThan(startSeconds + 10);
  await page.getByRole('button', { name: 'Pause' }).click();

  // 8. "Process again" queues a new run, and that run completes too.
  await page.getByRole('button', { name: 'Process again' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Process again' }).click();
  await expect(page.getByText('The call is in the queue')).toBeVisible();
  // The button is hidden while a run is active and comes back when it has finished.
  await expect(async () => {
    await page.reload();
    await expect(page.getByRole('button', { name: 'Process again' })).toBeVisible({ timeout: 2000 });
    await expect(page.getByText('Completed', { exact: true })).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 120_000 });
  // The page looks the same after one run and after two, so the jobs are counted in the database.
  expect(completedJobs()).toBe(2);
});
