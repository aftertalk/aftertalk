// The stall check of the Job flow section (item 41, #45): a `sent` job with no heartbeat for
// 3 minutes, or running for more than 4 hours, is dead. An engine restart is noticed the same way.
import 'server-only';

import { and, eq, sql } from 'drizzle-orm';

import { db } from '@/lib/db/client';
import { calls, jobs } from '@/lib/db/schema/app';
import { log } from '@/lib/log';

import { MAX_RUN_MS, STALL_AFTER_MS, STALL_GRACE_MS } from './constants';
import { retryOrFail } from './retry';
import { jobsState } from './state';

const isDead = (now: Date) => {
  const noHeartbeatSince = new Date(now.getTime() - STALL_AFTER_MS).toISOString();
  const startedBefore = new Date(now.getTime() - MAX_RUN_MS).toISOString();
  return sql`(coalesce(${jobs.lastHeartbeatAt}, ${jobs.sentAt}) < ${noHeartbeatSince}::timestamptz
              or ${jobs.sentAt} < ${startedBefore}::timestamptz)`;
};

/** Returns how many jobs were superseded. */
export async function stallCheck(now = new Date()): Promise<number> {
  // Jobs that kept running while web was down get a heartbeat in before they are judged.
  if (now.getTime() - (jobsState.startedAt ?? now.getTime()) < STALL_GRACE_MS) return 0;

  const candidates = await db
    .select({ id: jobs.id, callId: jobs.callId })
    .from(jobs)
    .where(and(eq(jobs.status, 'sent'), isDead(now)));
  let superseded = 0;
  for (const { id, callId } of candidates) {
    const job = await db.transaction(async (tx) => {
      // The call row first, as the result route and a call's deletion do, then the job row.
      const [call] = await tx.select({ id: calls.id }).from(calls).where(eq(calls.id, callId)).for('update');
      if (!call) return null;
      // Locked and tested again, so a result or heartbeat committed in between is kept.
      const [row] = await tx
        .select({ id: jobs.id, callId: jobs.callId, attempt: jobs.attempt })
        .from(jobs)
        .where(and(eq(jobs.id, id), eq(jobs.status, 'sent'), isDead(now)))
        .for('update');
      if (!row) return null;
      await tx
        .update(jobs)
        .set({ status: 'superseded', errorCode: 'stalled', finishedAt: now })
        .where(eq(jobs.id, row.id));
      await retryOrFail(tx, row, now);
      return row;
    });
    if (!job) continue;
    superseded++;
    log('warn', 'job stalled', { job_id: job.id, call_id: job.callId, attempt: job.attempt, error_code: 'stalled' });
  }
  return superseded;
}
