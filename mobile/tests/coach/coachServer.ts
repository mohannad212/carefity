// A fake `/v1` for the coach (prd/02 §5.9), on top of the training fake: the chat (a stream the
// test scripts or drives event by event), the history with `before`/`after` paging, clearing,
// feedback, memory, chip undo, proposals, the age confirmation and the swap. Rules kept from
// the backend: history is oldest first and `after` is strict; a chip's undo works only inside
// its window; only a pending proposal can be accepted; the swap is Pro only.
import type { FetchLike } from '@/api/client';

import { json, problem } from '../api/fakeServer';
import { TrainServer } from '../train/trainServer';

export interface StoredMessage {
  id: string;
  created_at: string;
  role: 'user' | 'assistant' | 'event';
  content: string;
  status: 'complete' | 'failed';
  actions: Record<string, unknown>[];
}

export interface SendCall {
  key: string | undefined;
  accept: string | undefined;
  content: string;
}

const encoder = new TextEncoder();
export const frame = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

/** A whole stream at once. */
export function sse(events: [string, unknown][]): Response {
  return new Response(new ReadableStream<Uint8Array>({
    start(c) {
      for (const [e, d] of events) c.enqueue(encoder.encode(frame(e, d)));
      c.close();
    },
  }), { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

/** A stream the test drives: `send` an event, then `close` it or `cut` the connection. */
export function liveStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const response = new Response(new ReadableStream<Uint8Array>({ start(c) { controller = c; } }),
                                { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
  return {
    response,
    send: (event: string, data: unknown) => controller.enqueue(encoder.encode(frame(event, data))),
    close: () => controller.close(),
    cut: () => controller.error(new TypeError('Network request failed')),
  };
}

let seq = 0;
const at = (minute: number) => new Date(Date.UTC(2026, 10, 7, 9, minute)).toISOString().replace('.000Z', 'Z');

export function message(role: StoredMessage['role'], content: string, extra: Partial<StoredMessage> = {}): StoredMessage {
  seq += 1;
  return { id: `0190f000-0000-7000-8000-${String(seq).padStart(12, '0')}`, created_at: at(seq), role, content,
           status: 'complete', actions: [], ...extra };
}

export const USER_REF = { id: '0190f000-0000-7000-8000-00000000aaaa', created_at: '2026-11-07T10:00:00Z' };

export class CoachServer extends TrainServer {
  messages: StoredMessage[] = [];
  sends: SendCall[] = [];
  /** What `POST /coach/messages` answers; the default is a short complete stream. */
  onSend: (call: SendCall) => Response = () => sse([
    ['message.accepted', { user_message: USER_REF, usage: { used: 1, limit: 5, bonus: 0 } }],
    ['delta', { text: 'Hi.' }],
    ['message.completed', { assistant_message: { ...message('assistant', 'Hi.'), created_at: '2026-11-07T10:00:01Z' } }],
  ]);
  coachUsage = { feature: 'coach_message', used: 2, limit: 5, bonus: 0, bonus_remaining_today: 0, period: 'day',
                 resets_at: '2026-11-08T00:00:00Z' };
  facts = [
    { id: '0190f000-0000-7000-8000-0000000f0001', kind: 'preference', content: 'Trains before work', created_at: '2026-11-01T07:00:00Z' },
    { id: '0190f000-0000-7000-8000-0000000f0002', kind: 'constraint', content: 'No dairy after 8 pm', created_at: '2026-11-02T07:00:00Z' },
  ];
  feedback: { messageId: string; body: Record<string, unknown> }[] = [];
  undos: { type: string; id: string }[] = [];
  /** Chip ids whose 5-minute window has passed. */
  expiredUndo = new Set<string>();
  proposals: Record<string, unknown>[] = [];
  decisions: string[] = [];
  ageConfirmations: string[] = [];
  swaps: Record<string, unknown>[] = [];
  historyQueries: string[] = [];

  override meOut() {
    return { ...super.meOut(), usage: [this.coachUsage], safety: { coaching_paused: false, restrictions: [] } };
  }

  private readonly trainFetch: FetchLike = (this as TrainServer).fetch;

  override readonly fetch: FetchLike = async (url, init) => {
    const u = new URL(url);
    const method = init.method ?? 'GET';
    const path = u.pathname;
    const coach = path.startsWith('/v1/coach/') || path === '/v1/plans/active/swap-exercise';
    if (!coach) return this.trainFetch(url, init);
    this.calls.push({ method, path });
    if (!this.online) throw new TypeError('Network request failed');
    const headers = Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>).map(([k, v]) => [k.toLowerCase(), v]));
    const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined;

    if (path === '/v1/coach/messages' && method === 'POST') {
      const call = { key: headers['idempotency-key'], accept: headers.accept, content: body.content };
      this.sends.push(call);
      return this.onSend(call);
    }
    if (path === '/v1/coach/messages' && method === 'GET') {
      this.historyQueries.push(u.search);
      const limit = Number(u.searchParams.get('limit') ?? 30);
      const after = u.searchParams.get('after');
      if (after) {
        const rows = this.messages.filter((m) => m.created_at > after);
        return json(200, { messages: rows.slice(0, limit), next_after: rows.length > limit ? rows[limit - 1]!.created_at : null, next_before: null });
      }
      const before = u.searchParams.get('before');
      const older = this.messages.filter((m) => !before || m.created_at < before);
      const page = older.slice(-limit);
      return json(200, { messages: page, next_before: older.length > limit ? page[0]!.created_at : null, next_after: null });
    }
    if (path === '/v1/coach/messages' && method === 'DELETE') {
      if (!body?.confirm) return problem(422, 'CONFIRMATION_REQUIRED');
      const deleted = this.messages.length;
      this.messages = [];
      return json(200, { deleted_messages: deleted, kept: { memory_facts: this.facts.length, injuries: 1, food_exclusions: 0 } });
    }
    const feedback = /^\/v1\/coach\/messages\/([^/]+)\/feedback$/.exec(path);
    if (feedback && method === 'POST') {
      this.feedback.push({ messageId: feedback[1]!, body });
      return new Response(null, { status: 204 });
    }
    if (path === '/v1/coach/memory' && method === 'GET') return json(200, { facts: this.facts });
    if (path.startsWith('/v1/coach/memory/') && method === 'DELETE') {
      const id = path.split('/').pop();
      this.facts = this.facts.filter((f) => f.id !== id);
      return new Response(null, { status: 204 });
    }
    if (path === '/v1/coach/undo' && method === 'POST') {
      if (this.expiredUndo.has(body.id)) return problem(409, 'UNDO_NOT_AVAILABLE');
      this.undos.push(body);
      return new Response(null, { status: 204 });
    }
    if (path === '/v1/coach/proposals' && method === 'GET') return json(200, { proposals: this.proposals });
    const decide = /^\/v1\/coach\/proposals\/([^/]+)\/(accept|decline|undo)$/.exec(path);
    if (decide && method === 'POST') {
      const [, id, decision] = decide;
      const p = this.proposals.find((x) => x.id === id);
      if (!p) return problem(404, 'NOT_FOUND');
      this.decisions.push(`${decision}:${id}`);
      if (decision === 'undo') {
        if (p.status !== 'accepted') return problem(409, 'UNDO_NOT_AVAILABLE');
        Object.assign(p, { status: 'undone', undo_until: null });
      } else {
        if (p.status !== 'pending') return problem(409, 'PROPOSAL_NOT_PENDING');
        const accepted = decision === 'accept';
        Object.assign(p, { status: accepted ? 'accepted' : 'declined', decided_at: '2026-11-07T10:05:00Z',
                           undo_until: accepted ? '2099-01-01T00:00:00Z' : null });
        if (accepted && this.plan) this.plan.sessions[0]!.exercises[0]!.name = 'Leg press';
      }
      return json(200, p);
    }
    if (path === '/v1/coach/age-confirmation' && method === 'POST') {
      this.ageConfirmations.push(body.birth_date);
      const adult = Number(body.birth_date.slice(0, 4)) <= 2007;
      return adult ? json(200, { status: 'confirmed', coaching_paused: false })
                   : json(202, { status: 'under_18', coaching_paused: true });
    }
    if (path === '/v1/plans/active/swap-exercise' && method === 'POST') {
      this.swaps.push(body);
      if (this.entitlement.tier !== 'pro') return problem(403, 'PRO_REQUIRED');
      const ex = this.plan?.sessions.flatMap((s) => s.exercises).find((e) => e.id === body.plan_exercise_id);
      if (!ex) return problem(404, 'NOT_FOUND');
      return json(200, { plan_exercise: { ...ex, name: 'Leg press', slug: 'leg-press' } });
    }
    return problem(404, 'NOT_FOUND');
  };
}

export function proposal(extra: Record<string, unknown> = {}) {
  return { id: '0190f000-0000-7000-8000-0000000e0001', kind: 'swap_exercise', summary: 'Goblet squat → leg press',
           reason: 'Your knee is sore on deep squats.', status: 'pending', plan_id: '0190f000-0000-7000-8000-0000000000c1',
           created_at: '2026-11-07T10:00:00Z', expires_at: '2026-11-14T10:00:00Z', decided_at: null, undo_until: null, ...extra };
}
