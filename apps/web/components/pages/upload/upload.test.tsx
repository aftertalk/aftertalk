/** @jest-environment jsdom */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { NextIntlClientProvider } from 'next-intl';

import en from '@/messages/en.json';

import { Upload } from './upload';

jest.mock('next/navigation', () => ({ useRouter: () => ({ refresh: jest.fn() }) }));

class FakeXhr {
  static sent: FakeXhr[] = [];
  headers: Record<string, string> = {};
  upload = {};
  status = 201;
  responseText = '{}';
  onload?: () => void;
  open() {}
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send() {
    FakeXhr.sent.push(this);
  }
}

test('a file removed while the batch runs is not uploaded', async () => {
  globalThis.XMLHttpRequest = FakeXhr as unknown as typeof XMLHttpRequest;
  const { container } = render(
    <NextIntlClientProvider locale="en" messages={en} timeZone="Europe/Warsaw">
      <Upload presets={[]} projectId="p" />
    </NextIntlClientProvider>
  );
  const files = ['one.wav', 'two.wav', 'three.wav'].map((name) => new File(['x'], name, { type: 'audio/wav' }));
  await act(async () => {
    fireEvent.change(container.querySelector('input[type=file]')!, { target: { files } });
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /^Upload|^Start/ }));
  });
  // one.wav is going up; two.wav is the first that can still be removed.
  await act(async () => {
    fireEvent.click(screen.getAllByRole('button', { name: en.upload.queue.remove })[0]);
  });
  await act(async () => FakeXhr.sent[0].onload!());
  await act(async () => FakeXhr.sent[1].onload!());
  expect(FakeXhr.sent.map((xhr) => xhr.headers['X-Aftertalk-Filename'])).toEqual(['one.wav', 'three.wav']);
});
