// The result route (item 42): signature check, then the rules of "Result callback" and "Storing a
// result" in the Job flow section, in one transaction. A tick runs after the commit.
import { and, eq } from 'drizzle-orm';

import { db } from '@/lib/db/client';
import { DatabaseError } from '@/lib/db/errors';
import { calls, jobs } from '@/lib/db/schema/app';
import { JobResult, type JobResultOutput } from '@/lib/engine/generated/schemas';
import { isJobId, readSigned } from '@/lib/jobs/callback';
import { MAX_RESULT_BYTES, RETRYABLE_CODES } from '@/lib/jobs/constants';
import { retryOrFail } from '@/lib/jobs/retry';
import { storeResult } from '@/lib/jobs/store-result';
import { tickSoon } from '@/lib/jobs/tick';
import { semanticError } from '@/lib/jobs/validate-result';
import { log } from '@/lib/log';

export const dynamic = 'force-dynamic';

type Outcome = { status: number; error?: string; stored?: boolean };

/** The model a result was made with, from the request stored at dispatch. */
function modelOf(request: unknown): string {
  const model = (request as { settings?: { llm?: { model?: unknown } } } | null)?.settings?.llm?.model;
  return typeof model === 'string' ? model : 'unknown';
}

export async function POST(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const callback = await readSigned(request, MAX_RESULT_BYTES);
  if (!callback.ok) return callback.response;
  const { jobId } = await params;
  if (!isJobId(jobId)) return Response.json({ error: 'unknown_job' }, { status: 404 });

  const parsed = JobResult.safeParse(callback.json);
  const body = parsed.success ? parsed.data : null;

  let outcome: Outcome;
  try {
    outcome = await storeOutcome(jobId, body);
  } catch (e) {
    // Anything but a value Postgres cannot hold (class 22) may work when the engine sends it again.
    if (!(e instanceof DatabaseError && e.code.startsWith('22'))) throw e;
    await db
      .update(jobs)
      .set(rejected('value_not_storable'))
      .where(and(eq(jobs.id, jobId), eq(jobs.status, 'sent')));
    log('error', 'result rejected', { job_id: jobId, error_code: 'contract_rejected' });
    outcome = { status: 422, error: 'invalid_body' };
  }

  // A finished job frees a place, and a retry may be waiting.
  if (outcome.stored || outcome.status === 422) tickSoon();
  return outcome.error
    ? Response.json({ error: outcome.error }, { status: outcome.status })
    : Response.json({ ok: true }, { status: outcome.status });
}

/** The engine does not resend after a 422, and the job is not computed again. */
const rejected = (reason: string) => ({
  status: 'failed' as const,
  errorCode: 'contract_rejected',
  errorMessage: `The result did not match the contract (${reason}).`,
  finishedAt: new Date(),
});

function storeOutcome(jobId: string, body: JobResultOutput | null): Promise<Outcome> {
  return db.transaction(async (tx): Promise<Outcome> => {
    // The call row is locked first and the job row second: the order a call's deletion and "Process
    // again" take them in, so two of these cannot wait for each other.
    const [found] = await tx.select({ callId: jobs.callId }).from(jobs).where(eq(jobs.id, jobId));
    if (!found) return { status: 404, error: 'unknown_job' };
    const [call] = await tx
      .select({ projectId: calls.projectId })
      .from(calls)
      .where(eq(calls.id, found.callId))
      .for('update');
    if (!call) return { status: 404, error: 'unknown_job' };
    const [locked] = await tx
      .select({
        id: jobs.id,
        callId: jobs.callId,
        attempt: jobs.attempt,
        status: jobs.status,
        request: jobs.request,
      })
      .from(jobs)
      .where(eq(jobs.id, jobId))
      .for('update');
    if (!locked) return { status: 404, error: 'unknown_job' };
    const job = { ...locked, projectId: call.projectId };
    const fields = { job_id: job.id, call_id: job.callId, project_id: job.projectId, attempt: job.attempt };

    const broken = body === null ? 'schema' : body.job_id !== jobId ? 'job_id_mismatch' : semanticError(body);
    if (broken !== null || body === null) {
      if (job.status === 'sent') {
        await tx
          .update(jobs)
          .set(rejected(broken ?? 'schema'))
          .where(eq(jobs.id, job.id));
        log('error', 'result rejected', { ...fields, error_code: 'contract_rejected' });
      }
      return { status: 422, error: 'invalid_body' };
    }

    if (job.status === 'queued') return { status: 409, error: 'job_not_sent' };
    // A late or duplicate result: superseded, or already stored.
    if (job.status !== 'sent') return { status: 200 };

    await storeResult(
      tx,
      { callId: job.callId, projectId: job.projectId, jobId: job.id, model: modelOf(job.request) },
      body
    );
    if (body.status === 'failed' && body.error && RETRYABLE_CODES.has(body.error.code)) {
      await retryOrFail(tx, job);
    }
    log(body.status === 'failed' ? 'warn' : 'info', 'result stored', {
      ...fields,
      ...(body.error ? { step: body.error.step, error_code: body.error.code } : {}),
    });
    return { status: 200, stored: true };
  });
}
