// The dispatch pass of the Job flow section (item 40): send queued jobs to the engine, oldest first
// across all organisations, while fewer than ENGINE_MAX_CONCURRENT_JOBS are `sent`.
import 'server-only';

import { and, asc, eq, isNull, lte, or, sql } from 'drizzle-orm';

import { env } from '@/env';
import { db } from '@/lib/db/client';
import {
  analysisTemplateFields,
  analysisTemplates,
  calls,
  categories,
  jobs,
  projectProviderChoice,
  projects,
  providerConnections,
  taxonomies,
} from '@/lib/db/schema/app';
import type { JobRequest, JobSettings, ScorecardAnalysis, TaxonomyNode } from '@/lib/engine/generated/model';
import { JobRequest as JobRequestSchema } from '@/lib/engine/generated/schemas';
import { sign } from '@/lib/engine/signing';
import { log } from '@/lib/log';
import { decryptSecret } from '@/lib/secrets';

import { DISPATCH_TIMEOUT_MS } from './constants';

const MAX_TAXONOMY_LEVELS = 3;
const MAX_SCORECARD_FIELDS = 20;

type QueuedJob = { id: string; callId: string; attempt: number };
type Connection = { adapter: string; baseUrl: string; apiKey: string | null; model: string | null };

/** The job cannot be sent as the project is set up; it fails with this code. */
class NotDispatchable extends Error {
  constructor(
    public readonly code: 'provider_missing' | 'contract_rejected',
    message: string
  ) {
    super(message);
  }
}

async function loadConnections(
  projectId: string
): Promise<Partial<Record<'speech' | 'llm' | 'diarization', Connection>>> {
  const rows = await db
    .select({
      slot: projectProviderChoice.slot,
      model: projectProviderChoice.model,
      adapter: providerConnections.adapter,
      baseUrl: providerConnections.baseUrl,
      apiKeyEncrypted: providerConnections.apiKeyEncrypted,
    })
    .from(projectProviderChoice)
    .innerJoin(providerConnections, eq(providerConnections.id, projectProviderChoice.connectionId))
    .where(eq(projectProviderChoice.projectId, projectId));
  const out: Partial<Record<'speech' | 'llm' | 'diarization', Connection>> = {};
  for (const row of rows) {
    let apiKey: string | null = null;
    if (row.apiKeyEncrypted) {
      try {
        apiKey = decryptSecret(row.apiKeyEncrypted);
      } catch {
        // Written with another SECRETS_KEY: the connection is unusable until its key is saved again.
        throw new NotDispatchable('provider_missing', `The stored key of the ${row.slot} connection cannot be read.`);
      }
    }
    out[row.slot] = { adapter: row.adapter, baseUrl: row.baseUrl, apiKey, model: row.model };
  }
  return out;
}

async function loadTaxonomy(projectId: string): Promise<TaxonomyNode[]> {
  const rows = await db
    .select({
      id: categories.id,
      parentId: categories.parentId,
      name: categories.name,
      description: categories.description,
    })
    .from(categories)
    .innerJoin(taxonomies, eq(taxonomies.id, categories.taxonomyId))
    .where(eq(taxonomies.projectId, projectId))
    .orderBy(asc(categories.displayOrder), asc(categories.createdAt));
  const childrenOf = (parentId: string | null, level: number): TaxonomyNode[] =>
    level > MAX_TAXONOMY_LEVELS
      ? []
      : rows
          .filter((row) => row.parentId === parentId)
          .map((row) => ({
            id: row.id,
            name: row.name,
            description: row.description,
            children: childrenOf(row.id, level + 1),
          }));
  return childrenOf(null, 1);
}

async function loadScorecard(projectId: string): Promise<ScorecardAnalysis | null> {
  const [template] = await db
    .select({ id: analysisTemplates.id })
    .from(analysisTemplates)
    .where(and(eq(analysisTemplates.projectId, projectId), eq(analysisTemplates.isActive, true)));
  if (!template) return null;
  const fields = await db
    .select()
    .from(analysisTemplateFields)
    .where(eq(analysisTemplateFields.templateId, template.id))
    .orderBy(asc(analysisTemplateFields.displayOrder))
    .limit(MAX_SCORECARD_FIELDS);
  if (fields.length === 0) return null;
  return {
    kind: 'scorecard',
    template_id: template.id,
    fields: fields.map((field) => {
      // Stored in upper case, sent in the lower case the contract lists.
      const answerType = field.answerType.toLowerCase() as 'text' | 'boolean' | 'choice' | 'numeric';
      return {
        id: field.id,
        label: field.label,
        prompt: field.prompt,
        answer_type: answerType,
        ...(answerType === 'choice' ? { options: field.options ?? [] } : {}),
      };
    }),
  };
}

/** The request for one job, keys included. Throws NotDispatchable when it cannot be built. */
export async function buildRequest(job: QueuedJob): Promise<JobRequest> {
  const [row] = await db
    .select({
      audioSha256: calls.audioSha256,
      forcedLanguage: calls.forcedLanguage,
      channelRoles: calls.channelRoles,
      projectId: projects.id,
      organizationId: projects.organizationId,
      allowedLanguages: projects.allowedLanguages,
    })
    .from(calls)
    .innerJoin(projects, eq(projects.id, calls.projectId))
    .where(eq(calls.id, job.callId));
  if (!row) throw new NotDispatchable('contract_rejected', 'The call no longer exists.');

  const { speech, llm, diarization } = await loadConnections(row.projectId);
  if (!speech?.model || !llm?.model) {
    throw new NotDispatchable('provider_missing', 'The project has no speech or no language model provider.');
  }
  const key = (connection: Connection) => (connection.apiKey ? { api_key: connection.apiKey } : {});

  const analyses: JobSettings['analyses'] = [{ kind: 'summary' }];
  const taxonomy = await loadTaxonomy(row.projectId);
  if (taxonomy.length > 0) analyses.push({ kind: 'call_reason', taxonomy });
  const scorecard = await loadScorecard(row.projectId);
  if (scorecard) analyses.push(scorecard);

  const request = {
    job_id: job.id,
    attempt: job.attempt,
    call_id: job.callId,
    audio_sha256: row.audioSha256,
    cache_namespace: row.organizationId,
    settings: {
      allowed_languages: (row.forcedLanguage ? [row.forcedLanguage] : row.allowedLanguages) as (
        'pl' | 'en' | 'uk' | 'de'
      )[],
      speech: { adapter: 'openai-compatible', base_url: speech.baseUrl, model: speech.model, ...key(speech) },
      channel_roles: row.channelRoles ?? { channel_0: 'customer', channel_1: 'agent' },
      ...(diarization
        ? { diarization: { adapter: 'pyannote-ai', base_url: diarization.baseUrl, ...key(diarization) } }
        : {}),
      llm: { adapter: 'openai-compatible', base_url: llm.baseUrl, model: llm.model, ...key(llm) },
      analyses,
    },
  } satisfies JobRequest;

  // Checked against the contract here, so a request the engine would refuse fails this one job
  // instead of going back to the queue for ever.
  if (!JobRequestSchema.safeParse(request).success) {
    throw new NotDispatchable('contract_rejected', 'The job request does not match the engine contract.');
  }
  return request;
}

/** The request as stored in `jobs.request`: everything but the keys. */
export function withoutKeys(request: JobRequest): unknown {
  const strip = <T extends { api_key?: unknown }>(connection: T) =>
    Object.fromEntries(Object.entries(connection).filter(([name]) => name !== 'api_key'));
  const { speech, llm, diarization, ...settings } = request.settings;
  return {
    ...request,
    settings: {
      ...settings,
      speech: strip(speech),
      llm: strip(llm),
      ...(diarization ? { diarization: strip(diarization) } : {}),
    },
  };
}

async function fail(job: QueuedJob, code: string, message: string, from: 'queued' | 'sent'): Promise<void> {
  await db
    .update(jobs)
    .set({ status: 'failed', errorCode: code, errorMessage: message, finishedAt: new Date() })
    .where(and(eq(jobs.id, job.id), eq(jobs.status, from)));
  log('warn', 'job not dispatched', { job_id: job.id, call_id: job.callId, attempt: job.attempt, error_code: code });
}

type SendOutcome = 'accepted' | 'no_answer' | 'rejected' | 'unavailable';

async function send(request: JobRequest): Promise<SendOutcome> {
  const body = Buffer.from(JSON.stringify(request), 'utf8');
  const url = new URL('/jobs', env.ENGINE_URL);
  let response: Response;
  try {
    response = await fetch(url, {
      method: 'POST',
      headers: { 'content-type': 'application/json', ...sign('POST', url.pathname, body) },
      body,
      redirect: 'manual',
      cache: 'no-store',
      signal: AbortSignal.timeout(DISPATCH_TIMEOUT_MS),
    });
  } catch (e) {
    // No answer within the timeout: the engine may have accepted the job. A connection error: it did not.
    return (e as Error)?.name === 'TimeoutError' ? 'no_answer' : 'unavailable';
  }
  // The body is not needed; release the connection.
  await response.body?.cancel().catch(() => {});
  // 409: the engine is already running this job.
  if (response.status === 202 || response.status === 409) return 'accepted';
  // The engine read this request and refused it as invalid or too large. Sending it again cannot
  // help, and going back to the queue would hold up every job behind it.
  if ([400, 413, 422].includes(response.status)) return 'rejected';
  // Anything else (401, 404, 5xx, a proxy's answer) is about the engine or the setup, not this job.
  return 'unavailable';
}

/** Returns how many jobs were sent. */
export async function dispatchPass(): Promise<number> {
  let sent = 0;
  for (;;) {
    const [{ n }] = await db
      .select({ n: sql<number>`count(*)::int` })
      .from(jobs)
      .where(eq(jobs.status, 'sent'));
    if (n >= env.ENGINE_MAX_CONCURRENT_JOBS) return sent;

    const now = new Date();
    const [job] = await db
      .select({ id: jobs.id, callId: jobs.callId, attempt: jobs.attempt })
      .from(jobs)
      .where(and(eq(jobs.status, 'queued'), or(isNull(jobs.dispatchAfter), lte(jobs.dispatchAfter, now))))
      .orderBy(asc(jobs.createdAt), asc(jobs.id))
      .limit(1);
    if (!job) return sent;

    let request: JobRequest;
    try {
      request = await buildRequest(job);
    } catch (e) {
      if (!(e instanceof NotDispatchable)) throw e;
      await fail(job, e.code, e.message, 'queued');
      continue;
    }

    // `sent` is committed before the request leaves, so a heartbeat or result that arrives at once
    // finds the job in the state it expects.
    const claimed = await db
      .update(jobs)
      .set({ status: 'sent', sentAt: now, lastHeartbeatAt: null, currentStep: null, request: withoutKeys(request) })
      .where(and(eq(jobs.id, job.id), eq(jobs.status, 'queued')))
      .returning({ id: jobs.id });
    // Deleted with its call, or taken by something else, since it was picked.
    if (claimed.length === 0) continue;

    const outcome = await send(request);
    if (outcome === 'accepted' || outcome === 'no_answer') {
      sent++;
      log('info', outcome === 'accepted' ? 'job sent' : 'job sent, no answer yet', {
        job_id: job.id,
        call_id: job.callId,
        attempt: job.attempt,
      });
      continue;
    }
    if (outcome === 'rejected') {
      await fail(job, 'contract_rejected', 'The engine refused the job request.', 'sent');
      continue;
    }
    // The engine is down or refuses work: back to the queue, without using an attempt, and stop.
    // The next tick sends it again, for as long as it takes.
    await db
      .update(jobs)
      .set({ status: 'queued', sentAt: null })
      .where(and(eq(jobs.id, job.id), eq(jobs.status, 'sent')));
    log('warn', 'engine not available, job stays queued', { job_id: job.id, call_id: job.callId });
    return sent;
  }
}
