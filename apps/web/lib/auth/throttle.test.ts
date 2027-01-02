import { sql } from '@/lib/db/client';
import { makeUser, PASSWORD, resetDb } from '@/test/fixtures';

import { auth } from './auth';
import {
  clearSignInFailures,
  returnSignInTry,
  SIGN_IN_MAX_FAILURES,
  SIGN_IN_WINDOW_SECONDS,
  signInKey,
  takeSignInTry,
} from './throttle';

afterAll(() => sql.end());
beforeEach(resetDb);

/** A sign-in as a browser sends it, through Better Auth's HTTP handler. */
const signInOverHttp = (email: string, password: string, ip: string) =>
  auth.handler(
    new Request('http://localhost:3000/api/auth/sign-in/email', {
      method: 'POST',
      headers: { 'content-type': 'application/json', origin: 'http://localhost:3000', 'x-forwarded-for': ip },
      body: JSON.stringify({ email, password }),
    })
  );

const countOf = async (email: string) =>
  (await sql<{ count: number }[]>`select count from auth.rate_limit where key = ${signInKey(email)}`)[0]?.count;

test('counts tries per account; the window expires; clearing resets', async () => {
  const t0 = Date.now();
  for (let i = 0; i < SIGN_IN_MAX_FAILURES; i++) expect(await takeSignInTry('A@Example.com', t0 + i)).toBe(true);
  expect(await takeSignInTry('a@example.com ', t0 + 100)).toBe(false);
  expect(await takeSignInTry('other@example.com', t0 + 100)).toBe(true);
  // A try given back can be taken again, once.
  await returnSignInTry('a@example.com');
  expect(await takeSignInTry('a@example.com', t0 + 100)).toBe(true);
  expect(await takeSignInTry('a@example.com', t0 + 100)).toBe(false);
  // Refused tries do not push the end of the window back.
  expect(await takeSignInTry('a@example.com', t0 + SIGN_IN_WINDOW_SECONDS * 1000 + 1)).toBe(true);
  expect(await countOf('a@example.com')).toBe(1);
  await clearSignInFailures('a@example.com');
  expect(await countOf('a@example.com')).toBeUndefined();
});

test('over HTTP: tries sent at the same moment do not get past the limit', async () => {
  const user = await makeUser('Victim');
  const answers = await Promise.all(
    Array.from({ length: 30 }, (_, i) => signInOverHttp(user.email, 'wrong password!', `10.1.0.${i + 1}`))
  );
  const count = (status: number) => answers.filter((r) => r.status === status).length;
  expect([count(401), count(429)]).toEqual([SIGN_IN_MAX_FAILURES, 30 - SIGN_IN_MAX_FAILURES]);
});

test('over HTTP: a malformed request neither uses up a try nor clears the count', async () => {
  const user = await makeUser('Victim');
  for (let i = 0; i < 5; i++) await takeSignInTry(user.email);
  const bodies = [
    { email: user.email, password: 1 },
    { email: user.email },
    { email: user.email, password: 'wrong password!', rememberMe: 'x' },
    { email: user.email, password: 'x'.repeat(200) },
  ];
  for (const body of bodies) {
    const res = await auth.handler(
      new Request('http://localhost:3000/api/auth/sign-in/email', {
        method: 'POST',
        headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
        body: JSON.stringify(body),
      })
    );
    expect([res.status, await countOf(user.email)]).toEqual([400, 5]);
  }
});

test('the row outlives the clean-up of Better Auth, which deletes by last_request', async () => {
  const now = Date.now();
  await takeSignInTry('a@example.com', now);
  const [row] = await sql<{ last_request: string }[]>`
    select last_request from auth.rate_limit where key = ${signInKey('a@example.com')}`;
  expect(Number(row.last_request)).toBe(now + SIGN_IN_WINDOW_SECONDS * 1000);
});

test('over HTTP: wrong passwords from ever-new IPs hit 429; a correct sign-in before that clears the count', async () => {
  const user = await makeUser('Victim');
  for (let i = 0; i < SIGN_IN_MAX_FAILURES - 1; i++) {
    expect((await signInOverHttp(user.email, 'wrong password!', `10.0.0.${i + 1}`)).status).toBe(401);
  }
  // A correct sign-in succeeds and wipes the failures, so the owner is not one try from a lockout.
  expect((await signInOverHttp(user.email, PASSWORD, '10.0.1.1')).status).toBe(200);
  expect(await countOf(user.email)).toBeUndefined();

  for (let i = 0; i < SIGN_IN_MAX_FAILURES; i++) {
    expect((await signInOverHttp(user.email, 'wrong password!', `10.0.2.${i + 1}`)).status).toBe(401);
  }
  expect((await signInOverHttp(user.email, 'wrong password!', '10.0.3.1')).status).toBe(429);
  expect((await signInOverHttp(user.email, PASSWORD, '10.0.3.2')).status).toBe(429);
});

test('endpoints with no use here are switched off', async () => {
  for (const path of ['/sign-up/email', '/request-password-reset', '/verify-email', '/change-email', '/update-user']) {
    const res = await auth.handler(
      new Request(`http://localhost:3000/api/auth${path}`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
        body: JSON.stringify({ email: 'x@example.com', password: 'abcdefghij', name: 'x' }),
      })
    );
    expect([path, res.status]).toEqual([path, 404]);
  }
});
