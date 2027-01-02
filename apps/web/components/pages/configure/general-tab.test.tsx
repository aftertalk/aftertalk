/** @jest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';

import { updateProject } from '@/lib/action/projects';
import en from '@/messages/en.json';

import { GeneralTab } from './general-tab';

jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: jest.fn() }) }));
jest.mock('@/lib/action/projects', () => ({ updateProject: jest.fn(async () => ({ ok: true })) }));

const G = en.projectConfig.general;
const save = jest.mocked(updateProject);
beforeEach(() => save.mockClear());

function field(retentionDays: number | null) {
  render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="Europe/Warsaw">
      <GeneralTab
        projectId="p"
        name="Project"
        description=""
        allowedLanguages={['en']}
        memberPiiAccess="full"
        retentionDays={retentionDays}
        canManage
        canManagePiiAccess
      />
    </NextIntlClientProvider>
  );
  return screen.getByLabelText<HTMLInputElement>(G.retention);
}

async function leaveWith(input: HTMLInputElement, value: string) {
  fireEvent.change(input, { target: { value } });
  await act(async () => {
    fireEvent.blur(input);
  });
}

test('a retention that deletes calls is saved only after a yes', async () => {
  const input = field(null);
  await leaveWith(input, '3');
  expect(screen.getByText('Delete calls older than 3 days?')).toBeTruthy();
  expect(save).not.toHaveBeenCalled();

  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: en.common.cancel }));
  });
  expect(input.value).toBe('');
  expect(save).not.toHaveBeenCalled();

  await leaveWith(input, '3');
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: G.retentionConfirm }));
  });
  expect(save).toHaveBeenCalledTimes(1);
  expect(save).toHaveBeenCalledWith('p', { retentionDays: 3 });
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('Enter asks the question without answering it', async () => {
  const input = field(null);
  input.focus();
  fireEvent.change(input, { target: { value: '3' } });
  let goesOn = true;
  await act(async () => {
    goesOn = fireEvent.keyDown(input, { key: 'Enter' });
  });
  // The browser would turn a key press that goes on into a click on the focused Cancel.
  expect(goesOn).toBe(false);
  expect(screen.getByRole('dialog')).toBeTruthy();
});

test('a longer retention, none, or a number the server refuses needs no question', async () => {
  const input = field(30);
  await leaveWith(input, '60');
  await leaveWith(input, '0');
  await leaveWith(input, '');
  expect(save.mock.calls.map(([, patch]) => patch.retentionDays)).toEqual([60, 0, null]);
});
