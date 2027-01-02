// A failed query must not reach a log as Drizzle throws it: the message holds every parameter (a
// whole transcript, when a result is stored), and Postgres adds the offending value. Next and Better
// Auth print what they catch, so the values are dropped here, where queries run, and not at each caller.
import { PgPreparedQuery } from 'drizzle-orm/pg-core';

/** A failed query: its SQLSTATE or network code, and nothing of what was in it. */
export class DatabaseError extends Error {
  constructor(public readonly code: string) {
    super(`Database error ${code}`);
    this.name = 'DatabaseError';
  }
}

function withoutValues(e: unknown): DatabaseError {
  const code = (e as { cause?: { code?: unknown } } | null)?.cause?.code;
  return new DatabaseError(typeof code === 'string' ? code : 'unknown');
}

type Run = (this: unknown, ...args: unknown[]) => Promise<unknown>;
const HIDDEN = Symbol.for('aftertalk.hideQueryValues');

/** Every Drizzle query runs through this one internal method; errors.test.ts fails if an update moves it. */
export function hideQueryValues(): void {
  const prototype = PgPreparedQuery.prototype as unknown as { queryWithCache: Run; [HIDDEN]?: true };
  // A development reload runs this module again.
  if (prototype[HIDDEN]) return;
  prototype[HIDDEN] = true;
  const run = prototype.queryWithCache;
  prototype.queryWithCache = async function (...args) {
    try {
      return await run.apply(this, args);
    } catch (e) {
      throw withoutValues(e);
    }
  };
}
