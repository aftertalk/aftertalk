// Starts the queue's timers once per process (items 15 and 39): a tick every 10 seconds and the
// retention task every hour. Called from instrumentation.ts when the server starts.
import 'server-only';

import { log } from '@/lib/log';

import { RETENTION_INTERVAL_MS, TICK_INTERVAL_MS } from './constants';
import { runRetention } from './retention';
import { jobsState } from './state';
import { tick } from './tick';

export function startJobs(): void {
  if (jobsState.timers) return;
  jobsState.startedAt = Date.now();
  const retention = () =>
    runRetention().catch((e) => log('error', `retention failed: ${e instanceof Error ? e.name : 'error'}`));
  jobsState.timers = [setInterval(() => void tick(), TICK_INTERVAL_MS), setInterval(retention, RETENTION_INTERVAL_MS)];
  // The timers must not keep a process alive that is shutting down.
  for (const timer of jobsState.timers) timer.unref();
  void tick();
}

export function stopJobs(): void {
  for (const timer of jobsState.timers ?? []) clearInterval(timer);
  jobsState.timers = undefined;
}
