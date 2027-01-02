import type { Call } from '@/lib/types';

const ACTIVE = new Set<string | undefined>(['queued', 'processing']);

/** True while a run of the call is queued or processing, its first one or a later one. */
export const isCallActive = (call: Pick<Call, 'status' | 'laterRun'>): boolean =>
  ACTIVE.has(call.status) || ACTIVE.has(call.laterRun?.status);
