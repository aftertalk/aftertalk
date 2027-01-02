import { inspect } from 'node:util';

import { eq } from 'drizzle-orm';

import { auth } from '@/lib/auth/auth';
import { makeUser, resetDb } from '@/test/fixtures';

import { db, sql } from './client';
import { DatabaseError } from './errors';
import { calls } from './schema/app';
import { user } from './schema/auth';

beforeEach(resetDb);
afterAll(() => sql.end());

test('a failed query keeps its code and loses its values, in and out of a transaction', async () => {
  const email = (await makeUser('Secretname')).email;
  const taken = { id: 'x', name: 'Secretname', email };
  const errors = await Promise.all([
    db
      .select()
      .from(calls)
      .where(eq(calls.id, 'Secretname'))
      .catch((e: unknown) => e),
    db
      .insert(user)
      .values(taken)
      .catch((e: unknown) => e),
    db.transaction((tx) => tx.insert(user).values(taken)).catch((e: unknown) => e),
  ]);
  expect(errors.map((e) => e instanceof DatabaseError && e.code)).toEqual(['22P02', '23505', '23505']);
  for (const e of errors) expect(inspect(e, { depth: 9, showHidden: true })).not.toMatch(/Secretname|example\.com/i);
});

test('Better Auth logs a failed sign-in query without the address', async () => {
  const printed: string[] = [];
  const spies = (['error', 'warn', 'log'] as const).map((level) =>
    jest.spyOn(console, level).mockImplementation((...args) => void printed.push(inspect(args, { depth: 9 })))
  );
  await sql`alter table auth."user" rename to user_gone`;
  try {
    const res = await auth.handler(
      new Request('http://localhost:3000/api/auth/sign-in/email', {
        method: 'POST',
        headers: { 'content-type': 'application/json', origin: 'http://localhost:3000' },
        body: JSON.stringify({ email: 'secretname@example.com', password: 'whatever-1' }),
      })
    );
    expect(res.status).toBe(500);
  } finally {
    await sql`alter table auth.user_gone rename to "user"`;
    spies.forEach((spy) => spy.mockRestore());
  }
  expect(printed.join('\n')).toContain('42P01');
  expect(printed.join('\n')).not.toContain('secretname');
});
