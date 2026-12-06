// In-memory queue state that must survive a development reload (item 15): one timer, one tick at a
// time, one start time. It lives on globalThis.__aftertalk, next to the setup token.
import 'server-only';

type JobsState = {
  /** When this process started the queue; the stall check waits from here. */
  startedAt?: number;
  timers?: NodeJS.Timeout[];
  tickRunning?: boolean;
  /** A tick was asked for while one was running: run once more when it ends. */
  tickAgain?: boolean;
};

const g = globalThis as unknown as { __aftertalk?: { jobs?: JobsState } };

export const jobsState: JobsState = ((g.__aftertalk ??= {}).jobs ??= {});
