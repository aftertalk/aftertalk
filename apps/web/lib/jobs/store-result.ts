// Writing one result callback body into the database, in the caller's transaction ("Storing a
// result" and "Action items" of the Job flow section). Used by the result route and by the seed
// script, so seeded calls are stored exactly as real ones. The body is trusted here: the route
// validates it against the contract before calling this.
import 'server-only';

import { and, eq, inArray } from 'drizzle-orm';

import type { Db } from '@/lib/db/client';
import {
  actionItems,
  analyses,
  analysisTemplates,
  calls,
  jobs,
  type JobStep,
  piiRanges,
  quotes,
  type Speaker,
  transcripts,
  type Turn,
  type Word,
} from '@/lib/db/schema/app';
import { renderText, sortRanges } from '@/lib/redaction';

type Tx = Parameters<Parameters<Db['transaction']>[0]>[0];

export type ResultQuote = {
  claim_path: string;
  turn: number;
  start_word?: number | null;
  end_word?: number | null;
  match: 'verbatim' | 'normalised' | 'other_turn' | 'unverified';
};

export type ResultAnalysis = {
  kind: 'summary' | 'call_reason' | 'scorecard';
  template_id?: string | null;
  status: 'completed' | 'failed';
  result?: unknown;
  error?: { code: string; message?: string | null } | null;
  quotes?: ResultQuote[];
};

export type ResultStep = {
  name: string;
  status: string;
  error_code?: string | null;
  cached?: boolean;
  tokens_in?: number;
  tokens_out?: number;
  duration_ms?: number;
};

export type ResultBody = {
  job_id: string;
  attempt: number;
  status: 'completed' | 'completed_with_errors' | 'failed';
  language?: 'pl' | 'en' | 'uk' | 'de' | null;
  duration_ms?: number | null;
  transcript?: { words: Word[]; turns: Turn[]; speakers: Speaker[] } | null;
  pii_ranges?:
    { start_word: number; end_word: number; type: (typeof piiRanges.$inferInsert)['type']; token: string }[] | null;
  analyses?: ResultAnalysis[] | null;
  steps: ResultStep[];
  error?: { step: string; code: string; message?: string | null } | null;
};

const toJobSteps = (steps: ResultStep[]): JobStep[] =>
  steps.map((s) => ({
    name: s.name,
    status: s.status,
    error_code: s.error_code ?? null,
    cached: s.cached === true,
    tokens: { input: s.tokens_in ?? 0, output: s.tokens_out ?? 0 },
    duration_ms: s.duration_ms ?? 0,
  }));

type SummaryActionItem = { description?: string; responsible_party?: string; deadline_mentioned?: string | null };

const sameText = (text: string) => text.trim().toLowerCase();

/**
 * A template deleted while the job ran: the scorecard is stored without it. Only a template of the
 * call's own project counts, so a result cannot point at another project's.
 */
async function existingTemplate(
  tx: Tx,
  projectId: string,
  templateId: string | null | undefined
): Promise<string | null> {
  if (!templateId) return null;
  const [row] = await tx
    .select({ id: analysisTemplates.id })
    .from(analysisTemplates)
    .where(and(eq(analysisTemplates.id, templateId), eq(analysisTemplates.projectId, projectId)));
  return row?.id ?? null;
}

/**
 * The "Action items" rule. A row someone worked on (status, notes or priority changed) is kept;
 * the rest are deleted. A new item is inserted unless a kept row says the same thing.
 */
async function mergeActionItems(
  tx: Tx,
  input: { callId: string; projectId: string },
  items: SummaryActionItem[],
  quoteRows: { id: string; claimPath: string }[]
): Promise<void> {
  const existing = await tx
    .select({
      id: actionItems.id,
      description: actionItems.description,
      status: actionItems.status,
      priority: actionItems.priority,
      notes: actionItems.notes,
    })
    .from(actionItems)
    .where(eq(actionItems.callId, input.callId))
    // Locked, so an edit committed while this runs is either seen here or waits for the commit.
    .for('update');
  const touched = existing.filter(
    (row) => row.status !== 'PENDING' || row.priority !== 'MEDIUM' || (row.notes !== null && row.notes.trim() !== '')
  );
  const untouched = existing.filter((row) => !touched.includes(row)).map((row) => row.id);
  if (untouched.length > 0) {
    await tx.delete(actionItems).where(and(eq(actionItems.callId, input.callId), inArray(actionItems.id, untouched)));
  }
  const kept = new Set(touched.map((row) => sameText(row.description)));
  const rows = items
    .map((item, index) => ({
      projectId: input.projectId,
      callId: input.callId,
      itemIndex: index,
      description: item.description ?? '',
      responsibleParty: item.responsible_party ?? 'unknown',
      deadlineMentioned: item.deadline_mentioned ?? null,
      quoteId: quoteRows.find((q) => q.claimPath === `action_items.${index}`)?.id ?? null,
    }))
    .filter((row) => !kept.has(sameText(row.description)));
  if (rows.length > 0) await tx.insert(actionItems).values(rows);
}

/**
 * A `failed` result stores nothing but the job's step report and error, so an earlier result stays
 * as it was. A completed one replaces the transcript, the ranges and every analysis of the call.
 */
export async function storeResult(
  tx: Tx,
  input: { callId: string; projectId: string; jobId: string; model: string },
  body: ResultBody
): Promise<void> {
  const finished = { steps: toJobSteps(body.steps), finishedAt: new Date() };
  if (body.status === 'failed' || !body.transcript) {
    await tx
      .update(jobs)
      .set({
        ...finished,
        status: 'failed',
        errorStep: body.error?.step ?? null,
        errorCode: body.error?.code ?? 'internal',
        errorMessage: body.error?.message ?? null,
      })
      .where(eq(jobs.id, input.jobId));
    return;
  }

  const { words, turns, speakers } = body.transcript;
  const ranges = (body.pii_ranges ?? []).map((r) => ({
    startWord: r.start_word,
    endWord: r.end_word,
    type: r.type,
    token: r.token,
  }));
  // The search text is the redacted transcript, so a search can never match a hidden word.
  const searchText = renderText(words, sortRanges(ranges), 'redacted');

  await tx
    .insert(transcripts)
    .values({ callId: input.callId, words, turns, speakers, searchText })
    .onConflictDoUpdate({
      target: transcripts.callId,
      set: { words, turns, speakers, searchText, updatedAt: new Date() },
    });
  await tx.delete(piiRanges).where(eq(piiRanges.callId, input.callId));
  if (ranges.length > 0) await tx.insert(piiRanges).values(ranges.map((r) => ({ ...r, callId: input.callId })));

  // Every analysis runs again in a re-run and replaces the stored one; quotes go with their analysis,
  // which sets `quote_id` of the call's action items to null.
  await tx.delete(analyses).where(eq(analyses.callId, input.callId));
  for (const analysis of body.analyses ?? []) {
    const [row] = await tx
      .insert(analyses)
      .values({
        callId: input.callId,
        jobId: input.jobId,
        kind: analysis.kind,
        templateId: await existingTemplate(tx, input.projectId, analysis.template_id),
        status: analysis.status,
        result: analysis.status === 'completed' ? (analysis.result ?? null) : null,
        errorCode: analysis.status === 'failed' ? (analysis.error?.code ?? 'internal') : null,
        model: input.model,
      })
      .returning({ id: analyses.id });
    const quoteRows =
      analysis.quotes && analysis.quotes.length > 0
        ? await tx
            .insert(quotes)
            .values(
              analysis.quotes.map((q) => ({
                analysisId: row.id,
                claimPath: q.claim_path,
                turn: q.turn,
                startWord: q.match === 'unverified' ? null : q.start_word,
                endWord: q.match === 'unverified' ? null : q.end_word,
                match: q.match,
              }))
            )
            .returning({ id: quotes.id, claimPath: quotes.claimPath })
        : [];
    if (analysis.kind !== 'summary' || analysis.status !== 'completed') continue;
    const items = (analysis.result as { action_items?: SummaryActionItem[] } | null)?.action_items ?? [];
    await mergeActionItems(tx, input, items, quoteRows);
  }

  await tx
    .update(calls)
    .set({ status: body.status, language: body.language ?? null, durationMs: body.duration_ms ?? null })
    .where(eq(calls.id, input.callId));
  await tx
    .update(jobs)
    .set({ ...finished, status: body.status })
    .where(eq(jobs.id, input.jobId));
}
