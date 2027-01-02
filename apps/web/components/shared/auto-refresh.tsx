'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';

// Same as the job tick: a status does not change much more often.
export const REFRESH_INTERVAL_MS = 10_000;

/** Re-reads the page while `active`, so a processed call shows up without a reload. Paused in a hidden tab. */
export function AutoRefresh({ active }: { active: boolean }) {
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    const refresh = () => document.visibilityState === 'visible' && router.refresh();
    const timer = setInterval(refresh, REFRESH_INTERVAL_MS);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [active, router]);
  return null;
}
