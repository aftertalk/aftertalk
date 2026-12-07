// The intervals, waits and limits of the Job flow section, in one place.
const SECOND = 1000;
const MINUTE = 60 * SECOND;

export const TICK_INTERVAL_MS = 10 * SECOND;
export const RETENTION_INTERVAL_MS = 60 * MINUTE;
/** How long `POST /jobs` may take. Without an answer the job stays `sent`. */
export const DISPATCH_TIMEOUT_MS = 30 * SECOND;
/** A `sent` job with no heartbeat for this long is dead. */
export const STALL_AFTER_MS = 3 * MINUTE;
/** The longest a job may run. */
export const MAX_RUN_MS = 4 * 60 * MINUTE;
/** No stall check for this long after web starts, so running jobs get a heartbeat in first. */
export const STALL_GRACE_MS = 3 * MINUTE;
export const MAX_ATTEMPTS = 3;
/** The wait before attempt 2 and before attempt 3. */
export const RETRY_WAIT_MS: Record<number, number> = { 2: 1 * MINUTE, 3: 10 * MINUTE };
/** The engine's error codes after which a new attempt may help. */
export const RETRYABLE_CODES: ReadonlySet<string> = new Set([
  'provider_unreachable',
  'provider_rate_limited',
  'internal',
]);
/** The largest result body web reads. A four-hour call's words are a few megabytes. */
export const MAX_RESULT_BYTES = 16 * 1024 * 1024;
/** The largest heartbeat body: a job id and a step name. */
export const MAX_HEARTBEAT_BYTES = 4 * 1024;
