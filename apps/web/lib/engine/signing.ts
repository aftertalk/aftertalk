// Signing of every request between web and the engine, in both directions (item 43, #75). Two
// headers: X-Aftertalk-Timestamp (Unix seconds) and X-Aftertalk-Signature, the hex HMAC-SHA256 of
// `{timestamp}.{METHOD}.{path}.{raw body}` with ENGINE_CALLBACK_SECRET. The engine's half is
// apps/engine/src/aftertalk/api/callback.py; both test the same vector.
import 'server-only';

import { createHmac, timingSafeEqual } from 'node:crypto';

import { env } from '@/env';

export const TIMESTAMP_HEADER = 'x-aftertalk-timestamp';
export const SIGNATURE_HEADER = 'x-aftertalk-signature';
/** A signature is accepted for this long before and after its timestamp. */
export const MAX_SKEW_SECONDS = 5 * 60;

function mac(timestamp: string, method: string, path: string, rawBody: Uint8Array): Buffer {
  return createHmac('sha256', env.ENGINE_CALLBACK_SECRET)
    .update(`${timestamp}.${method.toUpperCase()}.${path}.`)
    .update(rawBody)
    .digest();
}

/** The two headers for a request web sends. `path` is the URL path alone, for example `/jobs`. */
export function sign(method: string, path: string, rawBody: Uint8Array, now = Date.now()): Record<string, string> {
  const timestamp = String(Math.floor(now / 1000));
  return {
    [TIMESTAMP_HEADER]: timestamp,
    [SIGNATURE_HEADER]: mac(timestamp, method, path, rawBody).toString('hex'),
  };
}

/**
 * Whether both headers are well formed and the timestamp is fresh. Needs no body, so a route calls
 * it before it reads one.
 */
export function hasFreshHeaders(request: Request, now = Date.now()): boolean {
  const timestamp = request.headers.get(TIMESTAMP_HEADER) ?? '';
  const signature = request.headers.get(SIGNATURE_HEADER) ?? '';
  if (!/^\d{1,12}$/.test(timestamp) || !/^[0-9a-f]{64}$/.test(signature)) return false;
  return Math.abs(Math.floor(now / 1000) - Number(timestamp)) <= MAX_SKEW_SECONDS;
}

/** Whether a request the engine sent carries a fresh timestamp and the right signature. */
export function verify(request: Request, rawBody: Uint8Array, now = Date.now()): boolean {
  if (!hasFreshHeaders(request, now)) return false;
  const timestamp = request.headers.get(TIMESTAMP_HEADER) ?? '';
  const signature = request.headers.get(SIGNATURE_HEADER) ?? '';
  const expected = mac(timestamp, request.method, new URL(request.url).pathname, rawBody);
  return timingSafeEqual(expected, Buffer.from(signature, 'hex'));
}
