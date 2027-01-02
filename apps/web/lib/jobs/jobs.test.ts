// The job flow of phase 3: signing, the dispatch pass, the stall check, retries, and both internal
// routes. The engine is a mocked `fetch`; the result is the fixed one the engine's stub returns.
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { asc, eq } from 'drizzle-orm';

import { POST as progressRoute } from '@/app/internal/jobs/[jobId]/progress/route';
import { POST as resultRoute } from '@/app/internal/jobs/[jobId]/result/route';
import { getCallById, reprocessCall } from '@/lib/action/transcription';
import { db, sql } from '@/lib/db/client';
import {
  actionItems,
  analyses,
  analysisTemplateFields,
  analysisTemplates,
  calls,
  categories,
  jobs,
  piiRanges,
  projectProviderChoice,
  providerConnections,
  quotes,
  taxonomies,
  transcripts,
} from '@/lib/db/schema/app';
import { sign, SIGNATURE_HEADER, TIMESTAMP_HEADER, verify } from '@/lib/engine/signing';
import { encryptSecret } from '@/lib/secrets';
import { makeOrg, makeProject, makeUser, resetDb, signIn } from '@/test/fixtures';

import { dispatchPass } from './dispatch';
import { stallCheck } from './stall-check';
import { jobsState } from './state';
import { tick } from './tick';

jest.mock('next-intl/server', () => jest.requireActual('@/test/intl-server'));

const FIXED = JSON.parse(
  readFileSync(path.join(process.cwd(), '../../tests/fixtures/fixed-result.json'), 'utf8')
) as Record<string, unknown> & {
  transcript: { words: unknown[]; turns: { speaker: string; start_word: number; end_word: number }[] };
  analyses: { kind: string; result: { action_items?: { description: string }[] } }[];
};

const MINUTE = 60_000;
const fetchMock = jest.fn<Promise<Response>, [URL | string, RequestInit]>();
const realFetch = globalThis.fetch;

type Setup = { projectId: string; organizationId: string; callId: string; jobId: string; email: string };

async function setup(opts: { providers?: boolean } = {}): Promise<Setup> {
  const owner = await makeUser('Owner');
  const organizationId = await makeOrg(owner);
  const projectId = await makeProject(organizationId);
  if (opts.providers !== false) {
    for (const kind of ['speech', 'llm'] as const) {
      const [connection] = await db
        .insert(providerConnections)
        .values({
          organizationId,
          kind,
          adapter: 'openai-compatible',
          name: kind,
          baseUrl: `https://${kind}.example.com/v1`,
          apiKeyEncrypted: encryptSecret(`secret-${kind}-key`),
          dataLocation: 'eu',
        })
        .returning({ id: providerConnections.id });
      await db
        .insert(projectProviderChoice)
        .values({ projectId, slot: kind, connectionId: connection.id, model: `${kind}-model` });
    }
  }
  const { callId, jobId } = await addCall(projectId);
  return { projectId, organizationId, callId, jobId, email: owner.email };
}

async function addCall(projectId: string, createdAt = new Date()): Promise<{ callId: string; jobId: string }> {
  const [call] = await db
    .insert(calls)
    .values({
      projectId,
      originalFilename: 'call.wav',
      contentType: 'audio/wav',
      sizeBytes: 1000,
      audioSha256: 'a'.repeat(64),
    })
    .returning({ id: calls.id });
  const [job] = await db
    .insert(jobs)
    .values({ callId: call.id, attempt: 1, status: 'queued', createdAt })
    .returning({ id: jobs.id });
  return { callId: call.id, jobId: job.id };
}

const jobRow = async (jobId: string) => (await db.select().from(jobs).where(eq(jobs.id, jobId)))[0];
const jobsOf = (callId: string) => db.select().from(jobs).where(eq(jobs.callId, callId)).orderBy(asc(jobs.attempt));

function signedRequest(kind: 'result' | 'progress', jobId: string, body: unknown, headers?: Record<string, string>) {
  const pathname = `/internal/jobs/${jobId}/${kind}`;
  const raw = Buffer.from(typeof body === 'string' ? body : JSON.stringify(body), 'utf8');
  return new Request(`http://localhost:3000${pathname}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...sign('POST', pathname, raw), ...headers },
    body: raw,
  });
}

const postResult = (jobId: string, body: unknown, headers?: Record<string, string>) =>
  resultRoute(signedRequest('result', jobId, body, headers), { params: Promise.resolve({ jobId }) });
const postProgress = (jobId: string, body: unknown, headers?: Record<string, string>) =>
  progressRoute(signedRequest('progress', jobId, body, headers), { params: Promise.resolve({ jobId }) });

const fixedFor = (jobId: string, attempt = 1) => ({ ...FIXED, job_id: jobId, attempt });
/** A failed result as the engine serialises it: unset optional fields are explicit nulls. */
const failedFor = (jobId: string, code: string, attempt = 1) => ({
  job_id: jobId,
  attempt,
  status: 'failed',
  language: null,
  duration_ms: null,
  transcript: null,
  pii_ranges: null,
  analyses: null,
  steps: [
    {
      name: 'transcribe',
      status: 'failed',
      error_code: code,
      cached: false,
      tokens_in: 0,
      tokens_out: 0,
      duration_ms: 0,
    },
  ],
  error: { step: 'transcribe', code, message: null },
});

/** Lets a tick started with `tickSoon()` finish before the test looks at the database. */
async function settle() {
  for (let i = 0; i < 200 && jobsState.tickRunning; i++) await new Promise((resolve) => setTimeout(resolve, 10));
}

beforeAll(() => {
  globalThis.fetch = fetchMock as unknown as typeof fetch;
});
beforeEach(async () => {
  await settle();
  await resetDb();
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => new Response('{}', { status: 202 }));
  jobsState.startedAt = Date.now() - 10 * MINUTE;
});
afterAll(async () => {
  await settle();
  globalThis.fetch = realFetch;
  await sql.end({ timeout: 2 });
});

describe('signing', () => {
  const pathname = '/internal/jobs/33333333-3333-4333-8333-333333333399/progress';
  const body = Buffer.from('{"job_id":"33333333-3333-4333-8333-333333333399","step":"transcribe"}');
  const at = 1_700_000_000_000;

  test('the vector the engine tests too', () => {
    expect(sign('POST', pathname, body, at)).toEqual({
      [TIMESTAMP_HEADER]: '1700000000',
      [SIGNATURE_HEADER]: 'cd8b410397fcb7b6f80b147e5f96f74395e639678f106cafb0b5af14e25b846f',
    });
  });

  test('verify takes a fresh signature and refuses an old, altered or missing one', () => {
    const request = (headers: Record<string, string>, url = `http://web${pathname}`) =>
      new Request(url, { method: 'POST', headers });
    const headers = sign('POST', pathname, body, at);
    expect(verify(request(headers), body, at)).toBe(true);
    expect(verify(request(headers), body, at + 4 * MINUTE)).toBe(true);
    expect(verify(request(headers), body, at + 6 * MINUTE)).toBe(false);
    expect(verify(request(headers), body, at - 6 * MINUTE)).toBe(false);
    expect(verify(request(headers), Buffer.from('{}'), at)).toBe(false);
    expect(verify(request(headers, `http://web${pathname.replace('progress', 'result')}`), body, at)).toBe(false);
    expect(verify(request({ ...headers, [SIGNATURE_HEADER]: 'f'.repeat(64) }), body, at)).toBe(false);
    expect(verify(request({ ...headers, [SIGNATURE_HEADER]: 'zz' }), body, at)).toBe(false);
    expect(verify(request({}), body, at)).toBe(false);
  });
});

describe('an uploaded call, from queued to completed', () => {
  test('queued → sent → completed, with the fixed result stored', async () => {
    const { callId, jobId, organizationId } = await setup();

    await tick();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe('http://engine.test:8000/jobs');
    const sentBody = init.body as Buffer;
    const signed = new Request(String(url), { method: 'POST', headers: init.headers as Record<string, string> });
    expect(verify(signed, sentBody)).toBe(true);
    const sent = JSON.parse(sentBody.toString('utf8'));
    expect(sent).toMatchObject({
      job_id: jobId,
      attempt: 1,
      call_id: callId,
      audio_sha256: 'a'.repeat(64),
      cache_namespace: organizationId,
      settings: {
        allowed_languages: ['en', 'pl'],
        speech: { base_url: 'https://speech.example.com/v1', model: 'speech-model', api_key: 'secret-speech-key' },
        llm: { base_url: 'https://llm.example.com/v1', model: 'llm-model', api_key: 'secret-llm-key' },
        channel_roles: { channel_0: 'customer', channel_1: 'agent' },
        analyses: [{ kind: 'summary' }],
      },
    });
    expect(sent.settings.diarization).toBeUndefined();

    let job = await jobRow(jobId);
    expect(job.status).toBe('sent');
    expect(job.sentAt).not.toBeNull();
    // The stored request holds everything but the keys.
    expect(JSON.stringify(job.request)).not.toContain('secret-');
    expect(job.request).toMatchObject({ job_id: jobId, settings: { llm: { model: 'llm-model' } } });

    const beat = await postProgress(jobId, { job_id: jobId, step: 'transcribe' });
    expect(beat.status).toBe(204);
    job = await jobRow(jobId);
    expect(job.currentStep).toBe('transcribe');
    expect(job.lastHeartbeatAt).not.toBeNull();

    const stored = await postResult(jobId, fixedFor(jobId));
    expect(stored.status).toBe(200);
    await settle();

    job = await jobRow(jobId);
    expect(job.status).toBe('completed');
    expect(job.finishedAt).not.toBeNull();
    expect(job.steps).toHaveLength((FIXED.steps as unknown[]).length);
    const [call] = await db.select().from(calls).where(eq(calls.id, callId));
    expect(call).toMatchObject({ status: 'completed', language: 'pl', durationMs: FIXED.duration_ms });
    const [transcript] = await db.select().from(transcripts).where(eq(transcripts.callId, callId));
    expect(transcript.words).toHaveLength(FIXED.transcript.words.length);
    // The search text is the redacted one: the token is there, the name is not.
    expect(transcript.searchText).toContain('[OSOBA_1]');
    expect(transcript.searchText).not.toContain('Nowak');
    expect(await db.select().from(piiRanges).where(eq(piiRanges.callId, callId))).toHaveLength(
      (FIXED.pii_ranges as unknown[]).length
    );
    const analysisRows = await db.select().from(analyses).where(eq(analyses.callId, callId));
    expect(analysisRows.map((a) => a.kind).sort()).toEqual(FIXED.analyses.map((a) => a.kind).sort());
    expect(analysisRows.every((a) => a.model === 'llm-model' && a.jobId === jobId)).toBe(true);
    const summary = FIXED.analyses.find((a) => a.kind === 'summary')!;
    expect(await db.select().from(actionItems).where(eq(actionItems.callId, callId))).toHaveLength(
      summary.result.action_items?.length ?? 0
    );
    expect((await db.select().from(quotes)).length).toBeGreaterThan(0);

    // The same result again is a duplicate: 200 and nothing changes. A late heartbeat gets 409.
    const again = await postResult(jobId, fixedFor(jobId));
    expect(again.status).toBe(200);
    expect(await db.select().from(analyses).where(eq(analyses.callId, callId))).toHaveLength(analysisRows.length);
    expect((await postProgress(jobId, { job_id: jobId, step: 'summary' })).status).toBe(409);
    expect(await jobsOf(callId)).toHaveLength(1);
  });

  test('the same analysis kind twice is refused before the database sees it', async () => {
    const { callId, jobId } = await setup();
    await tick();
    const body = fixedFor(jobId) as unknown as { analyses: unknown[] };
    const twice = { ...body, analyses: [...body.analyses, body.analyses[0]] };
    expect((await postResult(jobId, twice)).status).toBe(422);
    expect(await db.select().from(transcripts).where(eq(transcripts.callId, callId))).toHaveLength(0);
    expect(await jobRow(jobId)).toMatchObject({ status: 'failed', errorCode: 'contract_rejected' });
  });
});

describe('a result Postgres cannot hold as it is', () => {
  const withFirstWord = (jobId: string, w: string) => {
    const body = structuredClone(fixedFor(jobId)) as unknown as { transcript: { words: { w: string }[] } };
    body.transcript.words[0].w = w;
    return body;
  };

  test('U+0000 and half a surrogate pair are cleaned, and the result is stored', async () => {
    const { callId, jobId } = await setup();
    await tick();
    expect((await postResult(jobId, withFirstWord(jobId, 'a\0b\ud83dc😀'))).status).toBe(200);
    const [row] = await db.select().from(transcripts).where(eq(transcripts.callId, callId));
    expect(row.words[0].w).toBe('ab\ufffdc😀');
    expect(await jobRow(jobId)).toMatchObject({ status: 'completed' });
  });

  test('a database error is logged by its code only', async () => {
    const { callId, jobId } = await setup();
    await tick();
    const lines: string[] = [];
    const spy = jest.spyOn(process.stderr, 'write').mockImplementation((line) => lines.push(String(line)) > 0);
    // Too long for an integer column: a value error, so the engine is told not to send it again.
    const tooLong = { ...withFirstWord(jobId, 'Secretname'), duration_ms: 3_000_000_000 };
    const refused = await postResult(jobId, tooLong);
    await sql`alter table app.transcripts rename to transcripts_gone`;
    const { jobId: second } = await addCall((await db.select().from(calls).where(eq(calls.id, callId)))[0].projectId);
    await db.update(jobs).set({ status: 'sent', sentAt: new Date() }).where(eq(jobs.id, second));
    try {
      await expect(postResult(second, withFirstWord(second, 'Secretname'))).rejects.toThrow(/^Database error 42P01$/);
    } finally {
      await sql`alter table app.transcripts_gone rename to transcripts`;
      spy.mockRestore();
    }
    expect(refused.status).toBe(422);
    expect(await jobRow(jobId)).toMatchObject({ status: 'failed', errorCode: 'contract_rejected' });
    expect((await jobRow(second)).status).toBe('sent');
    expect(lines.join('')).toContain('result rejected');
    expect(lines.join('')).not.toContain('Secretname');
  });
});

describe('the dispatch pass', () => {
  test('a project without providers fails the job with provider_missing', async () => {
    const { jobId } = await setup({ providers: false });
    expect(await dispatchPass()).toBe(0);
    expect(fetchMock).not.toHaveBeenCalled();
    const job = await jobRow(jobId);
    expect(job).toMatchObject({ status: 'failed', errorCode: 'provider_missing' });
    expect(job.finishedAt).not.toBeNull();
  });

  test('no more than ENGINE_MAX_CONCURRENT_JOBS are sent, oldest first', async () => {
    const first = await setup();
    await db
      .update(jobs)
      .set({ createdAt: new Date(Date.now() - 5 * MINUTE) })
      .where(eq(jobs.id, first.jobId));
    const second = await addCall(first.projectId, new Date(Date.now() - 4 * MINUTE));
    const third = await addCall(first.projectId, new Date(Date.now() - 3 * MINUTE));
    expect(await dispatchPass()).toBe(2);
    expect((await jobRow(first.jobId)).status).toBe('sent');
    expect((await jobRow(second.jobId)).status).toBe('sent');
    expect((await jobRow(third.jobId)).status).toBe('queued');
    // Nothing more goes out until a place is free.
    expect(await dispatchPass()).toBe(0);
    await db.update(jobs).set({ status: 'completed' }).where(eq(jobs.id, first.jobId));
    expect(await dispatchPass()).toBe(1);
    expect((await jobRow(third.jobId)).status).toBe('sent');
  });

  test('a job is not sent before its dispatch_after', async () => {
    const { jobId } = await setup();
    await db
      .update(jobs)
      .set({ dispatchAfter: new Date(Date.now() + MINUTE) })
      .where(eq(jobs.id, jobId));
    expect(await dispatchPass()).toBe(0);
    await db
      .update(jobs)
      .set({ dispatchAfter: new Date(Date.now() - 1000) })
      .where(eq(jobs.id, jobId));
    expect(await dispatchPass()).toBe(1);
  });

  test('an engine that is down or refuses work leaves the job queued, without using an attempt', async () => {
    const { jobId, projectId } = await setup();
    await addCall(projectId);
    fetchMock.mockImplementation(async () => new Response('busy', { status: 503 }));
    expect(await dispatchPass()).toBe(0);
    // The pass stops at the first refusal.
    expect(fetchMock).toHaveBeenCalledTimes(1);
    fetchMock.mockImplementation(async () => {
      throw new TypeError('fetch failed');
    });
    expect(await dispatchPass()).toBe(0);
    expect(await jobRow(jobId)).toMatchObject({ status: 'queued', attempt: 1, sentAt: null });
  });

  test('no answer within the timeout leaves the job sent; a 409 means it is running', async () => {
    const { jobId, projectId } = await setup();
    const second = await addCall(projectId);
    fetchMock.mockImplementationOnce(async () => {
      throw new DOMException('The operation timed out.', 'TimeoutError');
    });
    fetchMock.mockImplementationOnce(async () => new Response('{}', { status: 409 }));
    expect(await dispatchPass()).toBe(2);
    expect((await jobRow(jobId)).status).toBe('sent');
    expect((await jobRow(second.jobId)).status).toBe('sent');
  });

  test.each([400, 413, 422])(
    'a request the engine refuses with %i fails the job, and the next one goes out',
    async (status) => {
      const { jobId, projectId } = await setup();
      await db
        .update(jobs)
        .set({ createdAt: new Date(Date.now() - MINUTE) })
        .where(eq(jobs.id, jobId));
      const second = await addCall(projectId);
      fetchMock.mockImplementationOnce(async () => new Response('{}', { status }));
      expect(await dispatchPass()).toBe(1);
      expect(await jobRow(jobId)).toMatchObject({ status: 'failed', errorCode: 'contract_rejected' });
      expect((await jobRow(second.jobId)).status).toBe('sent');
    }
  );

  test.each([401, 404, 429, 500])('an engine that answers %i is treated as down: the job waits', async (status) => {
    const { jobId } = await setup();
    fetchMock.mockImplementation(async () => new Response('{}', { status }));
    expect(await dispatchPass()).toBe(0);
    expect(await jobRow(jobId)).toMatchObject({ status: 'queued', errorCode: null });
  });

  test('a scorecard, a diarization choice and a key that cannot be read', async () => {
    const { projectId, organizationId, jobId } = await setup();
    const [template] = await db
      .insert(analysisTemplates)
      .values({ projectId, name: 'Quality', isActive: true })
      .returning({ id: analysisTemplates.id });
    await db.insert(analysisTemplateFields).values([
      {
        templateId: template.id,
        label: 'Greeting',
        prompt: 'Did the agent greet?',
        answerType: 'BOOLEAN',
        displayOrder: 0,
      },
      {
        templateId: template.id,
        label: 'Tone',
        prompt: 'How was the tone?',
        answerType: 'CHOICE',
        options: ['good', 'bad'],
        displayOrder: 1,
      },
    ]);
    const [pyannote] = await db
      .insert(providerConnections)
      .values({
        organizationId,
        kind: 'diarization',
        adapter: 'pyannote-ai',
        name: 'pyannote',
        baseUrl: 'https://api.pyannote.ai/v1',
        apiKeyEncrypted: encryptSecret('secret-pyannote-key'),
        dataLocation: 'eu',
      })
      .returning({ id: providerConnections.id });
    await db.insert(projectProviderChoice).values({ projectId, slot: 'diarization', connectionId: pyannote.id });
    await dispatchPass();
    const sent = JSON.parse((fetchMock.mock.calls[0][1].body as Buffer).toString('utf8'));
    expect(sent.settings.diarization).toEqual({
      adapter: 'pyannote-ai',
      base_url: 'https://api.pyannote.ai/v1',
      api_key: 'secret-pyannote-key',
    });
    expect(sent.settings.analyses[1]).toMatchObject({
      kind: 'scorecard',
      template_id: template.id,
      fields: [
        { label: 'Greeting', answer_type: 'boolean' },
        { label: 'Tone', answer_type: 'choice', options: ['good', 'bad'] },
      ],
    });
    expect(sent.settings.analyses[1].fields[0].options).toBeUndefined();
    const stored = (await jobRow(jobId)).request as { settings: { diarization: object } };
    expect(stored.settings.diarization).toEqual({ adapter: 'pyannote-ai', base_url: 'https://api.pyannote.ai/v1' });

    // A key written with another SECRETS_KEY: the job fails as if the provider were missing.
    const next = await addCall(projectId);
    await db.update(jobs).set({ status: 'completed' }).where(eq(jobs.id, jobId));
    await db
      .update(providerConnections)
      .set({ apiKeyEncrypted: Buffer.alloc(40, 1) })
      .where(eq(providerConnections.id, pyannote.id));
    await dispatchPass();
    expect(await jobRow(next.jobId)).toMatchObject({ status: 'failed', errorCode: 'provider_missing' });
  });

  test('two ticks at once send a job once', async () => {
    const { jobId } = await setup();
    await Promise.all([tick(), tick(), tick()]);
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((await jobRow(jobId)).status).toBe('sent');
  });

  test('the forced language, the taxonomy and the redirect rule reach the request', async () => {
    const { callId, projectId } = await setup();
    await db
      .update(calls)
      .set({ forcedLanguage: 'pl', channelRoles: { channel_0: 'agent', channel_1: 'customer' } })
      .where(eq(calls.id, callId));
    const [taxonomy] = await db.insert(taxonomies).values({ projectId }).returning({ id: taxonomies.id });
    const [parent] = await db
      .insert(categories)
      .values({ taxonomyId: taxonomy.id, name: 'Billing' })
      .returning({ id: categories.id });
    await db.insert(categories).values({ taxonomyId: taxonomy.id, parentId: parent.id, name: 'Invoice' });
    await dispatchPass();
    const [, init] = fetchMock.mock.calls[0];
    expect(init.redirect).toBe('manual');
    const sent = JSON.parse((init.body as Buffer).toString('utf8'));
    expect(sent.settings.allowed_languages).toEqual(['pl']);
    expect(sent.settings.channel_roles).toEqual({ channel_0: 'agent', channel_1: 'customer' });
    expect(sent.settings.analyses).toMatchObject([
      { kind: 'summary' },
      { kind: 'call_reason', taxonomy: [{ id: parent.id, name: 'Billing', children: [{ name: 'Invoice' }] }] },
    ]);
  });
});

describe('the stall check and retries', () => {
  async function sentJob(age: { sent: number; heartbeat?: number }) {
    const made = await setup();
    await db
      .update(jobs)
      .set({
        status: 'sent',
        sentAt: new Date(Date.now() - age.sent),
        lastHeartbeatAt: age.heartbeat === undefined ? null : new Date(Date.now() - age.heartbeat),
      })
      .where(eq(jobs.id, made.jobId));
    return made;
  }

  test('a killed engine leads to a second job', async () => {
    const { callId, jobId } = await sentJob({ sent: 10 * MINUTE, heartbeat: 4 * MINUTE });
    const before = Date.now();
    expect(await stallCheck()).toBe(1);
    const [first, second] = await jobsOf(callId);
    expect(first).toMatchObject({ id: jobId, status: 'superseded', errorCode: 'stalled' });
    expect(first.finishedAt).not.toBeNull();
    expect(second).toMatchObject({ status: 'queued', attempt: 2 });
    const wait = second.dispatchAfter!.getTime() - before;
    expect(wait).toBeGreaterThan(MINUTE - 5000);
    expect(wait).toBeLessThan(MINUTE + 5000);
    // The old job's result arrives late: 200 and nothing is stored. Its heartbeat gets 409.
    expect((await postResult(jobId, fixedFor(jobId))).status).toBe(200);
    expect(await db.select().from(transcripts).where(eq(transcripts.callId, callId))).toHaveLength(0);
    expect((await postProgress(jobId, { job_id: jobId, step: 'transcribe' })).status).toBe(409);
  });

  test('a job with a fresh heartbeat, or one just sent, is left alone', async () => {
    const alive = await sentJob({ sent: 30 * MINUTE, heartbeat: MINUTE });
    const fresh = await sentJob({ sent: 2 * MINUTE });
    expect(await stallCheck()).toBe(0);
    expect((await jobRow(alive.jobId)).status).toBe('sent');
    expect((await jobRow(fresh.jobId)).status).toBe('sent');
  });

  test('never sent a heartbeat for 3 minutes, or running for more than 4 hours', async () => {
    const silent = await sentJob({ sent: 4 * MINUTE });
    const endless = await sentJob({ sent: 241 * MINUTE, heartbeat: 1000 });
    expect(await stallCheck()).toBe(2);
    expect((await jobRow(silent.jobId)).status).toBe('superseded');
    expect((await jobRow(endless.jobId)).status).toBe('superseded');
  });

  test('nothing is judged in the first 3 minutes after web starts', async () => {
    const { jobId } = await sentJob({ sent: 10 * MINUTE });
    jobsState.startedAt = Date.now() - MINUTE;
    expect(await stallCheck()).toBe(0);
    expect((await jobRow(jobId)).status).toBe('sent');
  });

  test('the third attempt is the last', async () => {
    const { callId, jobId } = await sentJob({ sent: 10 * MINUTE });
    await db.update(jobs).set({ attempt: 3 }).where(eq(jobs.id, jobId));
    expect(await stallCheck()).toBe(1);
    expect(await jobsOf(callId)).toHaveLength(1);
  });

  test('a failed result with a retryable code queues attempt 2, then 3 with a longer wait', async () => {
    const { callId, jobId } = await sentJob({ sent: MINUTE });
    expect((await postResult(jobId, failedFor(jobId, 'provider_unreachable'))).status).toBe(200);
    await settle();
    let rows = await jobsOf(callId);
    expect(rows[0]).toMatchObject({
      status: 'failed',
      errorCode: 'provider_unreachable',
      errorStep: 'transcribe',
    });
    expect(rows[1]).toMatchObject({ status: 'queued', attempt: 2 });
    expect((await db.select().from(calls).where(eq(calls.id, callId)))[0].status).toBe('pending');

    await db.update(jobs).set({ status: 'sent', sentAt: new Date() }).where(eq(jobs.id, rows[1].id));
    const before = Date.now();
    expect((await postResult(rows[1].id, failedFor(rows[1].id, 'internal', 2))).status).toBe(200);
    await settle();
    rows = await jobsOf(callId);
    expect(rows[2]).toMatchObject({ status: 'queued', attempt: 3 });
    expect(rows[2].dispatchAfter!.getTime() - before).toBeGreaterThan(9 * MINUTE);

    await db.update(jobs).set({ status: 'sent', sentAt: new Date() }).where(eq(jobs.id, rows[2].id));
    expect((await postResult(rows[2].id, failedFor(rows[2].id, 'provider_rate_limited', 3))).status).toBe(200);
    expect(await jobsOf(callId)).toHaveLength(3);
  });

  test('a failed result with any other code ends the run', async () => {
    const { callId, jobId } = await sentJob({ sent: MINUTE });
    expect((await postResult(jobId, failedFor(jobId, 'provider_auth'))).status).toBe(200);
    const rows = await jobsOf(callId);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ status: 'failed', errorCode: 'provider_auth' });
  });
});

describe('the internal routes refuse', () => {
  async function sent() {
    const made = await setup();
    await db.update(jobs).set({ status: 'sent', sentAt: new Date() }).where(eq(jobs.id, made.jobId));
    return made;
  }

  test('a wrong, old or missing signature with 401, before anything else', async () => {
    const { jobId } = await sent();
    const beat = { job_id: jobId, step: 'decode' };
    expect((await postResult(jobId, fixedFor(jobId), { [SIGNATURE_HEADER]: '0'.repeat(64) })).status).toBe(401);
    expect((await postResult(jobId, fixedFor(jobId), { [TIMESTAMP_HEADER]: '1700000000' })).status).toBe(401);
    expect((await postProgress(jobId, beat, { [SIGNATURE_HEADER]: '0'.repeat(64) })).status).toBe(401);
    expect((await postProgress(jobId, beat, { [TIMESTAMP_HEADER]: '1700000000' })).status).toBe(401);
    // A signature made for the heartbeat path does not open the result path.
    const pathname = `/internal/jobs/${jobId}/progress`;
    const raw = Buffer.from(JSON.stringify(fixedFor(jobId)));
    const crossed = new Request(`http://localhost:3000/internal/jobs/${jobId}/result`, {
      method: 'POST',
      headers: sign('POST', pathname, raw),
      body: raw,
    });
    expect((await resultRoute(crossed, { params: Promise.resolve({ jobId }) })).status).toBe(401);
    expect((await jobRow(jobId)).status).toBe('sent');
  });

  test('a request without the headers before its body is read, and a body over the cap with 413', async () => {
    const { jobId } = await sent();
    let pulled = 0;
    const endless = new ReadableStream<Uint8Array>({
      pull(controller) {
        pulled += 1;
        controller.enqueue(new Uint8Array(1024 * 1024));
      },
    });
    const unsigned = new Request(`http://localhost:3000/internal/jobs/${jobId}/progress`, {
      method: 'POST',
      body: endless,
      duplex: 'half',
    } as RequestInit);
    expect((await progressRoute(unsigned, { params: Promise.resolve({ jobId }) })).status).toBe(401);
    expect(pulled).toBeLessThanOrEqual(1);

    // A signed heartbeat larger than a heartbeat can be.
    const big = { job_id: jobId, step: 'x'.repeat(8 * 1024) };
    expect((await postProgress(jobId, big)).status).toBe(413);
    expect((await jobRow(jobId)).status).toBe('sent');
  });

  test('a scorecard that names another project template is stored without it', async () => {
    const { callId, jobId } = await sent();
    const other = await setup();
    const [foreign] = await db
      .insert(analysisTemplates)
      .values({ projectId: other.projectId, name: 'Theirs' })
      .returning({ id: analysisTemplates.id });
    const body = {
      ...fixedFor(jobId),
      analyses: [
        { kind: 'scorecard', template_id: foreign.id, status: 'failed', error: { code: 'internal' }, quotes: [] },
      ],
    };
    expect((await postResult(jobId, body)).status).toBe(200);
    expect(await db.select().from(analyses).where(eq(analyses.callId, callId))).toMatchObject([
      { kind: 'scorecard', templateId: null },
    ]);
  });

  test('an unknown job with 404 and a queued one with 409', async () => {
    const { jobId } = await setup();
    const unknown = '33333333-3333-4333-8333-333333333399';
    expect((await postResult(unknown, fixedFor(unknown))).status).toBe(404);
    expect((await postProgress(unknown, { job_id: unknown, step: 'decode' })).status).toBe(404);
    expect((await postResult('not-a-uuid', fixedFor(unknown))).status).toBe(404);
    expect((await postResult(jobId, fixedFor(jobId))).status).toBe(409);
    expect((await postProgress(jobId, { job_id: jobId, step: 'decode' })).status).toBe(409);
    expect((await jobRow(jobId)).status).toBe('queued');
  });

  test.each([
    ['not JSON', () => 'no json here'],
    ['a missing field', (id: string) => ({ job_id: id, attempt: 1, status: 'completed' })],
    ['another job id in the body', () => fixedFor('33333333-3333-4333-8333-333333333398')],
    [
      'turns with a gap',
      (id: string) => ({
        ...fixedFor(id),
        transcript: { ...FIXED.transcript, turns: FIXED.transcript.turns.slice(1) },
      }),
    ],
    [
      'a word whose speaker is not listed',
      (id: string) => ({
        ...fixedFor(id),
        transcript: { ...FIXED.transcript, speakers: [{ id: 'agent', label: 'A' }] },
      }),
    ],
    [
      'overlapping personal data ranges',
      (id: string) => ({
        ...fixedFor(id),
        pii_ranges: [
          { start_word: 2, end_word: 5, type: 'PERSON', token: '[P_1]' },
          { start_word: 5, end_word: 6, type: 'PERSON', token: '[P_2]' },
        ],
      }),
    ],
    [
      'a personal data range past the last word',
      (id: string) => ({
        ...fixedFor(id),
        pii_ranges: [{ start_word: 2, end_word: 5000, type: 'PERSON', token: '[P_1]' }],
      }),
    ],
    [
      'a quote outside its turn',
      (id: string) => ({
        ...fixedFor(id),
        analyses: [
          {
            ...(FIXED.analyses[0] as object),
            quotes: [{ claim_path: 'sentiment', turn: 1, start_word: 0, end_word: 30, match: 'verbatim' }],
          },
        ],
      }),
    ],
    [
      'a quote in a turn that does not exist',
      (id: string) => ({
        ...fixedFor(id),
        analyses: [
          {
            ...(FIXED.analyses[0] as object),
            quotes: [{ claim_path: 'sentiment', turn: 99, start_word: 0, end_word: 1, match: 'verbatim' }],
          },
        ],
      }),
    ],
  ])('%s with 422, and the sent job becomes failed', async (_name, make) => {
    const { callId, jobId } = await sent();
    const response = await postResult(jobId, make(jobId));
    expect(response.status).toBe(422);
    const job = await jobRow(jobId);
    expect(job).toMatchObject({ status: 'failed', errorCode: 'contract_rejected' });
    expect(job.finishedAt).not.toBeNull();
    expect(await db.select().from(transcripts).where(eq(transcripts.callId, callId))).toHaveLength(0);
    // Not computed again: no second job.
    expect(await jobsOf(callId)).toHaveLength(1);
  });

  test('a heartbeat with a bad body with 422, and the job keeps running', async () => {
    const { jobId } = await sent();
    expect((await postProgress(jobId, { job_id: jobId })).status).toBe(422);
    expect((await postProgress(jobId, { job_id: '33333333-3333-4333-8333-333333333398', step: 'x' })).status).toBe(422);
    expect((await jobRow(jobId)).status).toBe('sent');
  });
});

describe('action items across runs', () => {
  test('rows someone worked on are kept, the rest are replaced', async () => {
    const { callId, projectId, jobId } = await setup();
    await tick();
    await postResult(jobId, fixedFor(jobId));
    await settle();
    const first = await db
      .select()
      .from(actionItems)
      .where(eq(actionItems.callId, callId))
      .orderBy(actionItems.itemIndex);
    expect(first.length).toBeGreaterThanOrEqual(1);
    // Someone finished the first task and added one by hand that the model will not repeat.
    await db.update(actionItems).set({ status: 'DONE' }).where(eq(actionItems.id, first[0].id));
    const [manual] = await db
      .insert(actionItems)
      .values({ projectId, callId, itemIndex: 50, description: 'Call the bank', responsibleParty: 'agent', notes: 'x' })
      .returning({ id: actionItems.id });

    const [again] = await db
      .insert(jobs)
      .values({ callId, attempt: 1, status: 'sent', sentAt: new Date() })
      .returning();
    expect((await postResult(again.id, fixedFor(again.id))).status).toBe(200);
    await settle();
    const second = await db.select().from(actionItems).where(eq(actionItems.callId, callId));
    // The finished row is kept as it was and not inserted a second time; its old quote is gone.
    const kept = second.find((row) => row.id === first[0].id);
    expect(kept).toMatchObject({ status: 'DONE', quoteId: null });
    expect(second.filter((row) => row.description === first[0].description)).toHaveLength(1);
    expect(second.some((row) => row.id === manual.id)).toBe(true);
    // The untouched rows were deleted and inserted again from the new result.
    expect(second).toHaveLength(first.length + 1);
    for (const old of first.slice(1)) expect(second.some((row) => row.id === old.id)).toBe(false);
  });

  test('a run whose summary failed leaves the tasks as they are', async () => {
    const { callId, jobId } = await setup();
    await tick();
    await postResult(jobId, fixedFor(jobId));
    await settle();
    const before = await db.select().from(actionItems).where(eq(actionItems.callId, callId));
    const [again] = await db
      .insert(jobs)
      .values({ callId, attempt: 1, status: 'sent', sentAt: new Date() })
      .returning();
    const body = {
      ...fixedFor(again.id),
      status: 'completed_with_errors',
      analyses: [{ kind: 'summary', status: 'failed', error: { code: 'provider_auth' }, quotes: [] }],
    };
    expect((await postResult(again.id, body)).status).toBe(200);
    const after = await db.select().from(actionItems).where(eq(actionItems.callId, callId));
    expect(after.map((row) => row.id).sort()).toEqual(before.map((row) => row.id).sort());
    expect((await db.select().from(calls).where(eq(calls.id, callId)))[0].status).toBe('completed_with_errors');
    expect(await db.select().from(analyses).where(eq(analyses.callId, callId))).toMatchObject([
      { kind: 'summary', status: 'failed', errorCode: 'provider_auth', result: null },
    ]);
  });
});

describe('"Process again"', () => {
  test('is refused while a job is queued or running, then starts a new run', async () => {
    const { callId, projectId, jobId, email } = await setup();
    await signIn(email);
    expect((await getCallById(projectId, callId))?.reprocess).toBeNull();
    expect((await reprocessCall(projectId, callId)).ok).toBe(false);
    expect(await jobsOf(callId)).toHaveLength(1);

    await tick();
    await postResult(jobId, fixedFor(jobId));
    await settle();
    expect((await getCallById(projectId, callId))?.reprocess).toEqual({
      allowedLanguages: ['en', 'pl'],
      forcedLanguage: null,
    });

    fetchMock.mockClear();
    expect(await reprocessCall(projectId, callId, 'pl')).toEqual({ ok: true, data: undefined });
    await settle();
    const rows = await db.select().from(jobs).where(eq(jobs.callId, callId)).orderBy(asc(jobs.createdAt));
    expect(rows).toHaveLength(2);
    expect(rows[1]).toMatchObject({ attempt: 1, status: 'sent' });
    // The tick after the commit sent it, with the picked language alone.
    const sent = JSON.parse((fetchMock.mock.calls[0][1].body as Buffer).toString('utf8'));
    expect(sent.settings.allowed_languages).toEqual(['pl']);
    const [call] = await db.select().from(calls).where(eq(calls.id, callId));
    // The stored result stays until a new one replaces it.
    expect(call).toMatchObject({ forcedLanguage: 'pl', status: 'completed' });
  });

  test('a language outside the project list is refused and nothing is queued', async () => {
    const { callId, projectId, jobId, email } = await setup();
    await signIn(email);
    await db.update(jobs).set({ status: 'failed' }).where(eq(jobs.id, jobId));
    expect((await reprocessCall(projectId, callId, 'de')).ok).toBe(false);
    expect((await reprocessCall(projectId, callId, 'xx')).ok).toBe(false);
    expect(await jobsOf(callId)).toHaveLength(1);
    expect((await db.select().from(calls).where(eq(calls.id, callId)))[0].forcedLanguage).toBeNull();
  });
});
