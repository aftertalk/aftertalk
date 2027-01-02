// What both internal routes do before they look at the job: check the headers, read the raw body
// with a size cap and check the signature (items 42, 41a). The signature is over the raw bytes, so the body is read once
// here and parsed from the same bytes.
import 'server-only';

import { hasFreshHeaders, verify } from '@/lib/engine/signing';
import { storableText } from '@/lib/utils/storable-text';
import { isUuid } from '@/lib/utils/uuid';

export const isJobId = isUuid;

/** The body's bytes, or null when it is larger than `max`. */
export async function readCapped(request: Request, max: number): Promise<Buffer | null> {
  const declared = Number(request.headers.get('content-length') ?? '0');
  if (Number.isFinite(declared) && declared > max) return null;
  if (!request.body) return Buffer.alloc(0);
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > max) {
      await reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks);
}

// Only an escape can put these characters into JSON, so a body without one skips the slower parse.
const UNSTORABLE_ESCAPE = /\\u(?:0000|d[89a-f])/i;

/** JSON whose text values Postgres can store: one stray character must not cost a whole result. */
const parseStorable = (text: string): unknown =>
  UNSTORABLE_ESCAPE.test(text)
    ? JSON.parse(text, (_, value) => (typeof value === 'string' ? storableText(value) : value))
    : JSON.parse(text);

export type Callback = { ok: true; json: unknown } | { ok: false; response: Response };

const answer = (status: number, error: string): Callback => ({
  ok: false,
  response: Response.json({ error }, { status }),
});

/**
 * 401 for a missing, old or wrong signature, 413 for a body over `max`. The headers are checked
 * before the body is read, so a caller without them cannot make web hold a large body, and the
 * signature is checked before anything is parsed. A body that is not JSON comes back as `undefined`
 * and fails the route's schema.
 */
export async function readSigned(request: Request, max: number): Promise<Callback> {
  if (!hasFreshHeaders(request)) return answer(401, 'bad_signature');
  const raw = await readCapped(request, max);
  if (raw === null) return answer(413, 'body_too_large');
  if (!verify(request, raw)) return answer(401, 'bad_signature');
  try {
    return { ok: true, json: parseStorable(raw.toString('utf8')) };
  } catch {
    return { ok: true, json: undefined };
  }
}
