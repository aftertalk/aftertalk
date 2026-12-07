// The next job of a run after a stall or a retryable failure ("Jobs and attempts", item 41b, #57).
// Runs inside the caller's transaction and only writes rows; the caller runs a tick after its commit.
import 'server-only';

import type { Db } from '@/lib/db/client';
import { jobs } from '@/lib/db/schema/app';

import { MAX_ATTEMPTS, RETRY_WAIT_MS } from './constants';

export type Tx = Parameters<Parameters<Db['transaction']>[0]>[0];

/**
 * The caller has already taken the job out of `queued` and `sent`, so the call has no active job
 * and the new row passes the one-active-job index. At attempt 3 the run ends and no job is made.
 * Returns whether a new job was inserted.
 */
export async function retryOrFail(
  tx: Tx,
  job: { callId: string; attempt: number },
  now = new Date()
): Promise<boolean> {
  if (job.attempt >= MAX_ATTEMPTS) return false;
  const attempt = job.attempt + 1;
  await tx.insert(jobs).values({
    callId: job.callId,
    attempt,
    status: 'queued',
    dispatchAfter: new Date(now.getTime() + RETRY_WAIT_MS[attempt]),
  });
  return true;
}
