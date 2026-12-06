// The checks on a result body that the generated zod schema cannot express (item 42). Any failure
// makes the result route answer 422 and the job `failed` with `contract_rejected`.
import type { JobResultOutput } from '@/lib/engine/generated/schemas';

/** Returns the name of the first rule the body breaks, or null when it is sound. */
export function semanticError(body: JobResultOutput): string | null {
  if (body.status === 'failed') return body.error ? null : 'failed_without_error';
  if (body.error) return 'completed_with_error';
  const transcript = body.transcript;
  if (!transcript) return 'completed_without_transcript';

  const { words, turns, speakers } = transcript;
  const last = words.length - 1;
  const speakerIds = new Set(speakers.map((speaker) => speaker.id));
  if (speakerIds.size !== speakers.length) return 'speaker_twice';
  for (const word of words) {
    if (!speakerIds.has(word.speaker)) return 'word_speaker_unknown';
  }

  // Turns cover word 0 to the last word in order, without gaps or overlap.
  let next = 0;
  for (const turn of turns) {
    if (!speakerIds.has(turn.speaker)) return 'turn_speaker_unknown';
    if (turn.start_word !== next || turn.end_word < turn.start_word || turn.end_word > last)
      return 'turns_not_contiguous';
    next = turn.end_word + 1;
  }
  if (next !== words.length) return 'turns_do_not_cover_words';

  let previousEnd = -1;
  for (const range of [...(body.pii_ranges ?? [])].sort((a, b) => a.start_word - b.start_word)) {
    if (range.end_word < range.start_word || range.end_word > last) return 'pii_range_outside_words';
    if (range.start_word <= previousEnd) return 'pii_ranges_overlap';
    previousEnd = range.end_word;
  }

  const kinds = new Set<string>();
  for (const analysis of body.analyses ?? []) {
    if (kinds.has(analysis.kind)) return 'analysis_kind_twice';
    kinds.add(analysis.kind);
    for (const quote of analysis.quotes ?? []) {
      // `turn` is 1-based, the number shown to the model.
      const turn = turns[quote.turn - 1];
      if (!turn) return 'quote_turn_unknown';
      const hasRange = quote.start_word != null && quote.end_word != null;
      if (quote.match === 'unverified') {
        if (quote.start_word != null || quote.end_word != null) return 'unverified_quote_with_range';
        continue;
      }
      if (!hasRange) return 'quote_without_range';
      const start = quote.start_word as number;
      const end = quote.end_word as number;
      if (end < start || start < turn.start_word || end > turn.end_word) return 'quote_outside_turn';
    }
  }
  return null;
}
