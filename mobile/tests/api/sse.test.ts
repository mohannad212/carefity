// The SSE parser on chunks split anywhere (prd/08 §6.1): mid-line, mid-CRLF and mid-character
// give the same events as one chunk; the stream fails after the idle timeout.
import { NetworkError } from '@/api/errors';
import { SseParser, streamSSE } from '@/api/sse';

import { harness } from './fakeServer';

const STREAM =
  ': heartbeat\r\n\r\n' +
  'event: delta\r\ndata: {"text":"Café "}\r\n\r\n' +
  'event: delta\ndata: {"text":"🍳 eggs"}\n\n' +
  'id: 7\ndata: line one\ndata: line two\n\n' +
  'event: done\ndata: {}\r\n\r\n';

const EXPECTED = [
  { event: 'delta', data: '{"text":"Café "}', id: null },
  { event: 'delta', data: '{"text":"🍳 eggs"}', id: null },
  { event: 'message', data: 'line one\nline two', id: '7' },
  { event: 'done', data: '{}', id: '7' },
];

const bytes = new TextEncoder().encode(STREAM);

describe('SseParser', () => {
  it('parses the stream in one chunk', () => {
    expect(new SseParser().push(bytes)).toEqual(EXPECTED);
  });

  it('gives the same events when fed one byte at a time (splits inside CRLF and inside UTF-8)', () => {
    const parser = new SseParser();
    const events = [];
    for (const byte of bytes) events.push(...parser.push(new Uint8Array([byte])));
    expect(events).toEqual(EXPECTED);
  });

  it('gives the same events for every two-chunk split', () => {
    for (let cut = 1; cut < bytes.length; cut += 1) {
      const parser = new SseParser();
      const events = [...parser.push(bytes.slice(0, cut)), ...parser.push(bytes.slice(cut))];
      expect(events).toEqual(EXPECTED);
    }
  });

  it('holds an unfinished event until its blank line', () => {
    const parser = new SseParser();
    expect(parser.push('data: half')).toEqual([]);
    expect(parser.push('\n')).toEqual([]);
    expect(parser.push('\n')).toEqual([{ event: 'message', data: 'half', id: null }]);
  });
});

function streamOf(chunks: string[], stallAfter = false): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      if (!stallAfter) controller.close();
    },
  });
}

describe('streamSSE', () => {
  it('delivers events from the response body', async () => {
    const h = harness();
    h.server.handler = () => new Response(streamOf(['event: delta\ndata: a', '\n\nevent: done\ndata: {}\n\n']), { status: 200 });
    const got: string[] = [];
    await streamSSE(h.client, '/v1/coach/messages', { text: 'hi' }, { onEvent: (e) => got.push(e.event) });
    expect(got).toEqual(['delta', 'done']);
    expect(h.server.calls[0]?.headers.accept).toBe('text/event-stream');
    expect(h.server.calls[0]?.headers['idempotency-key']).toBeDefined();
  });

  it('fails with a network error when no bytes arrive within the idle timeout', async () => {
    const h = harness();
    h.server.handler = () => new Response(streamOf(['event: delta\ndata: a\n\n'], true), { status: 200 });
    const got: string[] = [];
    await expect(
      streamSSE(h.client, '/v1/coach/messages', {}, { onEvent: (e) => got.push(e.data) }, { idleTimeoutMs: 20 }),
    ).rejects.toBeInstanceOf(NetworkError);
    expect(got).toEqual(['a']);
  });
});
