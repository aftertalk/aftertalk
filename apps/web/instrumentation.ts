// Runs once when the server starts (item 15), never during `next build`: the setup token, then the
// job timers (tick every 10 seconds, retention every hour).
export async function register() {
  if (process.env.NEXT_RUNTIME !== 'nodejs') return;
  const { ensureSetupToken } = await import('./lib/auth/setup-token');
  await ensureSetupToken().catch(() => {
    // The database may not be migrated yet in development; /setup calls it again.
  });
  const { startJobs } = await import('./lib/jobs/queue');
  startJobs();
}
