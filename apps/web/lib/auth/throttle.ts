import { createHash, randomUUID } from 'node:crypto';

import { sql } from '@/lib/db/client';

// Sign-in tries per account, independent of the client IP. Better Auth's own limit is per IP, and
// without a trusted proxy the IP comes from a header the client can forge, so this is the limit that
// holds against password guessing on one account. A try is counted before its password is checked; a
// successful sign-in or a password reset clears the count, so a user who knows their password is
// locked out only while someone keeps failing on their account (at most 10 wrong tries per 10
// minutes). Shares Better Auth's rate_limit table; scripts/reset-owner.ts builds the same key.
//
// In these rows `last_request` is the END of the window. Better Auth deletes every row whose
// last_request is over a minute old, so a start time there would end a lockout after one minute.
export const SIGN_IN_WINDOW_SECONDS = 10 * 60;
export const SIGN_IN_MAX_FAILURES = 10;

export const signInKey = (email: string) =>
  `signin-email|${createHash('sha256').update(email.trim().toLowerCase()).digest('hex')}`;

/**
 * Takes one of the account's tries, before the password is checked; false when none is left. Counting
 * first and in one statement is what makes the limit hold for tries sent at the same moment: checking
 * a password takes long enough for dozens to pass a check that only reads the count. A window starts
 * at its first try and lasts SIGN_IN_WINDOW_SECONDS.
 */
export async function takeSignInTry(email: string, now = Date.now()): Promise<boolean> {
  const windowEnd = now + SIGN_IN_WINDOW_SECONDS * 1000;
  const taken = await sql`
    insert into auth.rate_limit (id, key, count, last_request)
    values (${randomUUID()}, ${signInKey(email)}, 1, ${windowEnd})
    on conflict (key) do update set
      count = case when auth.rate_limit.last_request < ${now} then 1 else auth.rate_limit.count + 1 end,
      last_request = case when auth.rate_limit.last_request < ${now} then ${windowEnd} else auth.rate_limit.last_request end
    where auth.rate_limit.last_request < ${now} or auth.rate_limit.count < ${SIGN_IN_MAX_FAILURES}
    returning count`;
  return taken.length > 0;
}

/** Gives a try back when the sign-in ended without an answer about the password (a malformed request). */
export async function returnSignInTry(email: string): Promise<void> {
  await sql`update auth.rate_limit set count = greatest(count - 1, 0) where key = ${signInKey(email)}`;
}

export async function clearSignInFailures(email: string): Promise<void> {
  await sql`delete from auth.rate_limit where key = ${signInKey(email)}`;
}
