/** @jest-environment jsdom */
import { act, render } from '@testing-library/react';

import { AutoRefresh, REFRESH_INTERVAL_MS } from './auto-refresh';

const refresh = jest.fn();
const router = { refresh };
jest.mock('next/navigation', () => ({ useRouter: () => router }));

test('refreshes while active and visible, and stops when the run ends', () => {
  jest.useFakeTimers();
  const visibility = jest.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  const pass = () => act(() => jest.advanceTimersByTime(REFRESH_INTERVAL_MS));

  const view = render(<AutoRefresh active />);
  pass();
  expect(refresh).toHaveBeenCalledTimes(1);
  visibility.mockReturnValue('hidden');
  pass();
  expect(refresh).toHaveBeenCalledTimes(1);
  // Coming back to the tab does not wait for the next turn.
  visibility.mockReturnValue('visible');
  document.dispatchEvent(new Event('visibilitychange'));
  expect(refresh).toHaveBeenCalledTimes(2);

  view.rerender(<AutoRefresh active={false} />);
  pass();
  expect(refresh).toHaveBeenCalledTimes(2);
});
