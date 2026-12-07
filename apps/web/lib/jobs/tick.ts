// All queue work in one function (item 39): the stall check, then the dispatch pass. A timer calls
// it every 10 seconds; upload, "Process again" and the result route call it once after their commit.
// Web runs as one replica, so a flag in this process keeps two ticks from running at once.
import 'server-only';

import { log } from '@/lib/log';

import { dispatchPass } from './dispatch';
import { stallCheck } from './stall-check';
import { jobsState } from './state';

/** Never throws: a failed tick is logged, and the timer runs the next one. */
export async function tick(): Promise<void> {
  if (jobsState.tickRunning) {
    // The running pass may already be past the row this caller just committed.
    jobsState.tickAgain = true;
    return;
  }
  jobsState.tickRunning = true;
  try {
    do {
      jobsState.tickAgain = false;
      await stallCheck();
      await dispatchPass();
    } while (jobsState.tickAgain);
  } catch (e) {
    log('error', `tick failed: ${e instanceof Error ? e.name : 'error'}`);
  } finally {
    jobsState.tickRunning = false;
  }
}

/** For callers that answer a request: start a tick and do not wait for it. */
export function tickSoon(): void {
  void tick();
}
