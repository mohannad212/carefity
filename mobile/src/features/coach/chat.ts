// Sending a message to the coach and following its reply (prd/08 §4.2, prd/02 §5.9, prd/05 §15).
//
// - **One message in flight.** `pending` holds it: the text, its idempotency key, and the reply
//   so far (the status line, the deltas, the chips). `message.completed` moves the user's message
//   and the reply into the history cache and empties `pending`, so nothing shows twice.
// - **One key per message, reused on every retry.** "Tap to retry" resends the same key: the
//   server retries a failed message, or returns the saved reply as JSON if it had finished.
// - **A cut connection isn't a failed reply.** The server keeps generating, so after a network
//   error (or on returning to the foreground) the reply is looked for with `?after=` a few times
//   before "Tap to retry" is offered.
// - **Refusals before the stream** keep the typed text in the box: `COACH_BUSY` and
//   `CONSENT_REQUIRED` show a notice, `QUOTA_EXHAUSTED` the limit sheet, `COACHING_PAUSED` the
//   safety sheet (never an upgrade surface).
import type { QueryClient } from '@tanstack/react-query';
import { create } from 'zustand';

import { type ApiClient, api } from '@/api/client';
import { keys } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { newId } from '@/api/ids';
import { type SseEvent, streamSSE } from '@/api/sse';

import { type CoachMessage, type CoachReply, type CoachUsage, appendMessages, coachApi, coachKeys } from './service';

export type Phase = 'sending' | 'streaming' | 'recovering' | 'failed';
export type Failure = 'cut_off' | 'unavailable' | 'lost' | 'generic';

export interface Pending {
  key: string;
  content: string;
  userMessage: { id: string; created_at: string } | null;
  reply: string;
  statusLine: string | null;
  actions: Record<string, unknown>[];
  phase: Phase;
  failure: Failure | null;
}

export interface Limit {
  reason: string;
  used: number;
  limit: number;
  resetsAt: string | null;
}

export interface Paused {
  resourcesUrl: string | null;
  confirmAge: boolean;
}

export type Notice = 'busy' | 'consent' | 'tooLong' | 'cleared';

interface ChatState {
  pending: Pending | null;
  draft: string;
  usage: CoachUsage | null;
  limit: Limit | null;
  paused: Paused | null;
  notice: Notice | null;
  setDraft(draft: string): void;
  setNotice(notice: Notice | null): void;
  closeLimit(): void;
  closePaused(): void;
  reset(): void;
}

const initial = { pending: null, draft: '', usage: null, limit: null, paused: null, notice: null };

export const useCoachChat = create<ChatState>((set) => ({
  ...initial,
  setDraft: (draft) => set({ draft }),
  setNotice: (notice) => set({ notice }),
  closeLimit: () => set({ limit: null }),
  closePaused: () => set({ paused: null }),
  reset: () => set(initial),
}));

/** How hard to look for a reply after the connection dropped; the tests shorten it. */
export const recovery = { tries: 6, delayMs: 2_000 };

const get = () => useCoachChat.getState();
const patch = (key: string, change: Partial<Pending>) =>
  useCoachChat.setState((s) => (s.pending?.key === key ? { pending: { ...s.pending, ...change } } : {}));
const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Send what's in the box. Ignored while a reply is on its way. */
export async function sendMessage(queryClient: QueryClient, content: string, client: ApiClient = api): Promise<void> {
  const text = content.trim();
  const busy = get().pending;
  if (!text || (busy && busy.phase !== 'failed')) return;
  if (busy) keepFailed(queryClient, busy);
  useCoachChat.setState({
    draft: '',
    notice: null,
    usage: null, // `/me` until this message's `message.accepted` brings the new count
    pending: { key: newId(), content: text, userMessage: null, reply: '', statusLine: null, actions: [], phase: 'sending', failure: null },
  });
  await run(queryClient, client);
}

/** Moving on from a failed message: what the server saved of it (the user's message, and any
 *  partial reply, marked failed) stays in the list, as it would after a reload. A message the
 *  server never accepted wasn't saved, so it goes, as it would after a reload. */
function keepFailed(queryClient: QueryClient, p: Pending): void {
  if (!p.userMessage) return;
  const user: CoachMessage = { ...p.userMessage, role: 'user', content: p.content, status: 'complete', actions: [] };
  const partial: CoachMessage[] = p.reply
    ? [{ id: `${p.userMessage.id}-partial`, created_at: p.userMessage.created_at, role: 'assistant', content: p.reply,
         status: 'failed', actions: [] }]
    : [];
  appendMessages(queryClient, [user, ...partial]);
}

/** "Tap to retry": the same message, with the same key. */
export async function retry(queryClient: QueryClient, client: ApiClient = api): Promise<void> {
  const p = get().pending;
  if (!p || p.phase !== 'failed') return;
  patch(p.key, { phase: 'sending', failure: null, reply: '', statusLine: null, actions: [] });
  await run(queryClient, client);
}

/** Back in the foreground during a reply: the stream may have died while the app slept. */
export async function resume(queryClient: QueryClient, client: ApiClient = api): Promise<void> {
  const p = get().pending;
  if (p && p.userMessage && (p.phase === 'streaming' || p.phase === 'sending')) await recover(queryClient, client, p.key);
}

async function run(queryClient: QueryClient, client: ApiClient): Promise<void> {
  const p = get().pending;
  if (!p) return;
  try {
    await streamSSE(client, '/v1/coach/messages', { content: p.content }, {
      onEvent: (event) => onEvent(queryClient, p.key, event),
      onJson: (body) => complete(queryClient, p.key, body as CoachReply),
    }, { idempotencyKey: p.key });
    const after = get().pending;
    // The stream ended without `message.completed` or `error`: the reply may still be coming.
    if (after?.key === p.key && after.phase !== 'failed') await recover(queryClient, client, p.key);
  } catch (error) {
    if (error instanceof ApiError) refused(queryClient, client, p.key, error);
    else if (get().pending?.userMessage) await recover(queryClient, client, p.key);
    else patch(p.key, { phase: 'failed', failure: 'lost' });
  }
}

function onEvent(queryClient: QueryClient, key: string, event: SseEvent): void {
  let data: Record<string, unknown>;
  try {
    data = JSON.parse(event.data) as Record<string, unknown>;
  } catch {
    return;
  }
  const p = get().pending;
  if (p?.key !== key) return;
  switch (event.event) {
    case 'message.accepted':
      useCoachChat.setState({ usage: (data.usage as CoachUsage | undefined) ?? get().usage });
      patch(key, { userMessage: data.user_message as Pending['userMessage'], phase: 'streaming' });
      break;
    case 'status':
      patch(key, { statusLine: typeof data.text === 'string' ? data.text : null });
      break;
    case 'delta':
      patch(key, { reply: p.reply + (typeof data.text === 'string' ? data.text : ''), statusLine: null, phase: 'streaming' });
      break;
    case 'action':
      patch(key, { actions: [...p.actions, data] });
      if (data.type === 'safety' && data.coaching_paused) void queryClient.invalidateQueries({ queryKey: keys.me });
      break;
    case 'message.completed':
      finish(queryClient, key, data.assistant_message as CoachMessage);
      break;
    case 'error':
      patch(key, { phase: 'failed', failure: p.reply ? 'cut_off' : 'unavailable', statusLine: null });
      useCoachChat.setState({ usage: null });
      void queryClient.invalidateQueries({ queryKey: keys.me }); // the unit was refunded
      break;
  }
}

/** A resend the server answered with the saved reply (`Idempotent-Replay`). */
function complete(queryClient: QueryClient, key: string, reply: CoachReply): void {
  if (reply.usage) useCoachChat.setState({ usage: reply.usage });
  patch(key, { userMessage: reply.user_message });
  finish(queryClient, key, reply.assistant_message);
}

function finish(queryClient: QueryClient, key: string, assistant: CoachMessage): void {
  const p = get().pending;
  if (p?.key !== key) return;
  const user: CoachMessage[] = p.userMessage
    ? [{ id: p.userMessage.id, created_at: p.userMessage.created_at, role: 'user', content: p.content, status: 'complete', actions: [] }]
    : [];
  appendMessages(queryClient, [...user, assistant]);
  // The meter goes back to `/me`, read again: a safety template's unit is refunded (prd/05 §8.1).
  useCoachChat.setState({ pending: null, usage: null });
  void queryClient.invalidateQueries({ queryKey: keys.me });
  if (assistant.actions.some((a) => typeof a.type === 'string' && a.type.endsWith('_proposed'))) {
    void queryClient.invalidateQueries({ queryKey: coachKeys.proposals });
  }
}

/** Look for the reply the server kept writing after the connection dropped. */
async function recover(queryClient: QueryClient, client: ApiClient, key: string): Promise<void> {
  const since = get().pending?.userMessage?.created_at;
  if (!since) {
    patch(key, { phase: 'failed', failure: 'lost' });
    return;
  }
  patch(key, { phase: 'recovering', statusLine: null });
  for (let attempt = 0; attempt < recovery.tries; attempt += 1) {
    if (get().pending?.key !== key) return; // finished some other way meanwhile
    try {
      const page = await coachApi.after(since, client);
      const reply = page.messages.find((m) => m.role === 'assistant');
      if (reply?.status === 'complete') {
        finish(queryClient, key, reply);
        return;
      }
      if (reply?.status === 'failed') {
        patch(key, { phase: 'failed', failure: 'cut_off', reply: reply.content });
        return;
      }
    } catch {
      // still offline: try again after the delay
    }
    await sleep(recovery.delayMs);
  }
  patch(key, { phase: 'failed', failure: 'lost' });
}

function refused(queryClient: QueryClient, client: ApiClient, key: string, error: ApiError): void {
  const p = get().pending;
  if (p?.key !== key) return;
  const giveBack = (extra: Partial<ChatState>) => useCoachChat.setState({ pending: null, draft: p.content, ...extra });
  const d = error.details;
  switch (error.code) {
    case 'COACH_BUSY':
    case 'IDEMPOTENCY_IN_PROGRESS':
      // On a retry, "busy" means the first attempt is still answering: wait for it instead.
      if (p.userMessage) void recover(queryClient, client, key);
      else giveBack({ notice: 'busy' });
      return;
    case 'QUOTA_EXHAUSTED':
      giveBack({
        limit: {
          reason: typeof d.reason === 'string' ? d.reason : 'daily_limit',
          used: Number(d.used ?? 0),
          limit: Number(d.limit ?? 0),
          resetsAt: typeof d.resets_at === 'string' ? d.resets_at : null,
        },
      });
      return;
    case 'COACHING_PAUSED':
      giveBack({
        paused: {
          resourcesUrl: typeof d.resources_url === 'string' ? d.resources_url : null,
          confirmAge: d.action_required === 'confirm_age',
        },
      });
      return;
    case 'CONSENT_REQUIRED':
      giveBack({ notice: 'consent' });
      return;
    case 'MESSAGE_TOO_LONG':
    case 'VALIDATION_ERROR':
      giveBack({ notice: 'tooLong' });
      return;
    case 'COACH_UNAVAILABLE':
      patch(key, { phase: 'failed', failure: 'unavailable' });
      return;
    default:
      patch(key, { phase: 'failed', failure: 'generic' });
  }
}
