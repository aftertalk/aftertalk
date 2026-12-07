// The heartbeat route (item 41a, #45). For a `sent` job: store the time and the step, 204. Any other
// status: 409. Unknown job (its call was deleted): 404. On 409 and 404 the engine stops the job.
import { and, eq } from 'drizzle-orm';

import { db } from '@/lib/db/client';
import { jobs } from '@/lib/db/schema/app';
import { Heartbeat } from '@/lib/engine/generated/schemas';
import { isJobId, readSigned } from '@/lib/jobs/callback';
import { MAX_HEARTBEAT_BYTES } from '@/lib/jobs/constants';

export const dynamic = 'force-dynamic';

export async function POST(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const callback = await readSigned(request, MAX_HEARTBEAT_BYTES);
  if (!callback.ok) return callback.response;
  const { jobId } = await params;
  if (!isJobId(jobId)) return Response.json({ error: 'unknown_job' }, { status: 404 });

  const body = Heartbeat.safeParse(callback.json);
  if (!body.success || body.data.job_id !== jobId) return Response.json({ error: 'invalid_body' }, { status: 422 });

  const updated = await db
    .update(jobs)
    .set({ lastHeartbeatAt: new Date(), currentStep: body.data.step })
    .where(and(eq(jobs.id, jobId), eq(jobs.status, 'sent')))
    .returning({ id: jobs.id });
  if (updated.length > 0) return new Response(null, { status: 204 });

  const [job] = await db.select({ id: jobs.id }).from(jobs).where(eq(jobs.id, jobId));
  return Response.json({ error: job ? 'job_not_running' : 'unknown_job' }, { status: job ? 409 : 404 });
}
