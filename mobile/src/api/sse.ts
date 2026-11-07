// Server-sent events over `expo/fetch` (prd/08 §6.1), for the coach's streamed replies (M6).
// The network splits the stream wherever it likes: an event, a line, or a UTF-8 character can
// arrive across two chunks, so the parser buffers until a blank line ends the event. The stream
// fails after 30 seconds with no bytes at all; the server's heartbeat comments keep it alive
// (prd/02 §13), so there is no overall timeout.
import type { ApiClient, RequestOptions } from './client';
import { NetworkError } from './errors';

export interface SseEvent {
  event: string;
  data: string;
  id: string | null;
}

export const SSE_IDLE_TIMEOUT_MS = 30_000;

/** An incremental `text/event-stream` parser (the WHATWG rules the API uses). */
export class SseParser {
  private buffer = '';
  private data: string[] = [];
  private event = '';
  private id: string | null = null;
  private readonly decoder = new TextDecoder();

  /** Feed raw bytes or text; returns every event the chunk completed. */
  push(chunk: Uint8Array | string): SseEvent[] {
    this.buffer += typeof chunk === 'string' ? chunk : this.decoder.decode(chunk, { stream: true });
    const events: SseEvent[] = [];
    for (;;) {
      const match = /\r\n|\r|\n/.exec(this.buffer);
      if (!match) break;
      // A lone '\r' at the end may be the first half of '\r\n': wait for the next chunk.
      if (match[0] === '\r' && match.index === this.buffer.length - 1) break;
      const line = this.buffer.slice(0, match.index);
      this.buffer = this.buffer.slice(match.index + match[0].length);
      const done = this.line(line);
      if (done) events.push(done);
    }
    return events;
  }

  private line(line: string): SseEvent | null {
    if (line === '') {
      if (this.data.length === 0) {
        this.event = '';
        return null;
      }
      const out = { event: this.event || 'message', data: this.data.join('\n'), id: this.id };
      this.data = [];
      this.event = '';
      return out;
    }
    if (line.startsWith(':')) return null; // a comment: the heartbeat
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') this.data.push(value);
    else if (field === 'event') this.event = value;
    else if (field === 'id' && !value.includes('\0')) this.id = value;
    return null;
  }
}

export interface SseHandlers {
  onEvent(event: SseEvent): void;
  /** The server answered with JSON instead of a stream: a resend of a finished request
   *  (`Idempotent-Replay`). Without this handler the JSON is ignored. */
  onJson?(body: unknown): void;
}

/**
 * POST `body` to `path` and deliver each event until the server ends the stream (or hand a JSON
 * answer to `onJson`). Rejects with
 * a `NetworkError` after 30 s without bytes, or with the `ApiError` the request failed with.
 */
export async function streamSSE(
  client: ApiClient,
  path: string,
  body: unknown,
  handlers: SseHandlers,
  options: Pick<RequestOptions, 'idempotencyKey' | 'signal'> & { idleTimeoutMs?: number } = {},
): Promise<void> {
  const idleMs = options.idleTimeoutMs ?? SSE_IDLE_TIMEOUT_MS;
  const res = await client.open('POST', path, {
    body,
    idempotencyKey: options.idempotencyKey,
    signal: options.signal,
    headers: { Accept: 'text/event-stream' },
    timeoutMs: idleMs, // until the first byte
  });
  if ((res.headers.get('Content-Type') ?? '').includes('application/json')) {
    const text = await res.text();
    handlers.onJson?.(text ? JSON.parse(text) : null);
    return;
  }
  const reader = res.body?.getReader();
  if (!reader) throw new NetworkError('The stream has no body');
  const parser = new SseParser();
  const cancel = () => void reader.cancel().catch(() => undefined);
  options.signal?.addEventListener('abort', cancel);
  try {
    await pump(reader, parser, handlers, idleMs);
  } finally {
    options.signal?.removeEventListener('abort', cancel);
  }
}

async function pump(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  parser: SseParser,
  handlers: SseHandlers,
  idleMs: number,
): Promise<void> {
  for (;;) {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const idle = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new NetworkError(`No bytes for ${idleMs} ms`)), idleMs);
    });
    let chunk: ReadableStreamReadResult<Uint8Array>;
    try {
      chunk = await Promise.race([reader.read(), idle]);
    } catch (error) {
      void reader.cancel().catch(() => undefined);
      throw error;
    } finally {
      clearTimeout(timer);
    }
    if (chunk.done) break;
    for (const event of parser.push(chunk.value)) handlers.onEvent(event);
  }
  // An event the stream ended in the middle of is dropped, as the WHATWG rules say.
}
