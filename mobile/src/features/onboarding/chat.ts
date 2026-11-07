// The onboarding chat (prd/05 §9, prd/02 §5.4): the coach's streaming, on its own route, with
// `profile_draft` events that fill the summary card live. The same rules as the coach's chat
// (`features/coach/chat.ts`): one message in flight, one idempotency key per message reused by
// "Tap to retry" (the server answers a finished one with its saved reply as JSON). There's no
// history route for this chat: the messages live here for the session, and the draft, which is
// what matters, comes back from `GET /onboarding` on a restart.
import { create } from 'zustand';

import { type ApiClient, api } from '@/api/client';
import { ApiError } from '@/api/errors';
import { newId } from '@/api/ids';
import { type SseEvent, streamSSE } from '@/api/sse';
import type { CoachReply } from '@/features/coach/service';

import type { Draft, Summary } from './service';

export interface Line {
  id: string;
  role: 'user' | 'assistant';
  content: string;
}

export interface Pending {
  key: string;
  content: string;
  reply: string;
  statusLine: string | null;
  phase: 'sending' | 'streaming' | 'failed';
  failure: 'unavailable' | 'cut_off' | 'lost' | 'generic' | null;
}

/** Why the chat can't go on, each pointing to the form. */
export type Stop = 'limit' | 'paused' | 'complete' | null;

interface OnboardingState {
  lines: Line[];
  pending: Pending | null;
  input: string;
  draft: Draft;
  missing: string[] | null;
  stop: Stop;
  /** The confirmed summary, carried from the form through the screenings to completion. */
  summary: Summary | null;
  /** Holds the onboarding screens up while the plan is revealed, after `/me` says completed. */
  revealing: boolean;
  setInput(input: string): void;
  setDraft(draft: Draft, missing: string[]): void;
  setSummary(summary: Summary): void;
  setRevealing(revealing: boolean): void;
  reset(): void;
}

const initial = { lines: [], pending: null, input: '', draft: {}, missing: null, stop: null, summary: null, revealing: false };

export const useOnboarding = create<OnboardingState>((set) => ({
  ...initial,
  setInput: (input) => set({ input }),
  setDraft: (draft, missing) => set({ draft, missing }),
  setSummary: (summary) => set({ summary }),
  setRevealing: (revealing) => set({ revealing }),
  reset: () => set(initial),
}));

const get = () => useOnboarding.getState();
const patch = (key: string, change: Partial<Pending>) =>
  useOnboarding.setState((s) => (s.pending?.key === key ? { pending: { ...s.pending, ...change } } : {}));

export async function sendOnboarding(content: string, client: ApiClient = api): Promise<void> {
  const text = content.trim();
  const busy = get().pending;
  if (!text || (busy && busy.phase !== 'failed') || get().stop) return;
  if (busy) useOnboarding.setState((s) => ({ lines: [...s.lines, { id: busy.key, role: 'user', content: busy.content }] }));
  useOnboarding.setState({
    input: '',
    pending: { key: newId(), content: text, reply: '', statusLine: null, phase: 'sending', failure: null },
  });
  await run(client);
}

export async function retryOnboarding(client: ApiClient = api): Promise<void> {
  const p = get().pending;
  if (!p || p.phase !== 'failed') return;
  patch(p.key, { phase: 'sending', failure: null, reply: '', statusLine: null });
  await run(client);
}

async function run(client: ApiClient): Promise<void> {
  const p = get().pending;
  if (!p) return;
  try {
    await streamSSE(client, '/v1/onboarding/messages', { content: p.content }, {
      onEvent: (event) => onEvent(p.key, event),
      onJson: (body) => finish(p.key, (body as CoachReply).assistant_message.content),
    }, { idempotencyKey: p.key });
    if (get().pending?.key === p.key && get().pending?.phase !== 'failed') patch(p.key, { phase: 'failed', failure: 'lost' });
  } catch (error) {
    if (error instanceof ApiError) refused(p.key, error);
    else patch(p.key, { phase: 'failed', failure: 'lost', statusLine: null });
  }
}

function onEvent(key: string, event: SseEvent): void {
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
      patch(key, { phase: 'streaming' });
      break;
    case 'status':
      patch(key, { statusLine: typeof data.text === 'string' ? data.text : null });
      break;
    case 'delta':
      patch(key, { reply: p.reply + (typeof data.text === 'string' ? data.text : ''), statusLine: null, phase: 'streaming' });
      break;
    case 'profile_draft':
      get().setDraft((data.profile ?? {}) as Draft, Array.isArray(data.missing) ? (data.missing as string[]) : []);
      break;
    case 'message.completed': {
      const message = data.assistant_message as { content?: string } | undefined;
      finish(key, message?.content ?? p.reply);
      break;
    }
    case 'error':
      patch(key, { phase: 'failed', failure: p.reply ? 'cut_off' : 'unavailable', statusLine: null });
      break;
  }
}

function finish(key: string, reply: string): void {
  const p = get().pending;
  if (p?.key !== key) return;
  useOnboarding.setState((s) => ({
    pending: null,
    lines: [...s.lines, { id: `${key}-u`, role: 'user', content: p.content }, { id: `${key}-a`, role: 'assistant', content: reply }],
  }));
}

function refused(key: string, error: ApiError): void {
  const p = get().pending;
  if (p?.key !== key) return;
  const stop = (why: Stop) => useOnboarding.setState({ pending: null, input: p.content, stop: why });
  switch (error.code) {
    case 'QUOTA_EXHAUSTED':
      stop('limit');
      return;
    case 'COACHING_PAUSED':
      stop('paused');
      return;
    case 'ONBOARDING_COMPLETE':
      stop('complete');
      return;
    case 'COACH_UNAVAILABLE':
      patch(key, { phase: 'failed', failure: 'unavailable' });
      return;
    case 'COACH_BUSY':
    case 'IDEMPOTENCY_IN_PROGRESS': // a retry while the first attempt is still answering
      patch(key, { phase: 'failed', failure: 'lost' });
      return;
    default:
      patch(key, { phase: 'failed', failure: 'generic' });
  }
}
