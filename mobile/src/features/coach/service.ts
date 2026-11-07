// The coach's routes (prd/02 §5.9) and the chips its replies carry (prd/08 §4.2). Reads are
// TanStack Query hooks; the history lives under `['coach', 'messages']` and is written by the
// stream (`chat.ts`), never refetched behind the user's back.
import { useInfiniteQuery, useQuery, type InfiniteData, type QueryClient } from '@tanstack/react-query';

import { type ApiClient, api } from '@/api/client';
import type { Schemas } from '@/api/endpoints';

export type CoachMessage = Schemas['CoachMessageOut'];
export type CoachHistory = Schemas['CoachHistoryOut'];
export type CoachReply = Schemas['CoachReplyOut'];
export type CoachUsage = Schemas['CoachUsageOut'];
export type CoachFact = Schemas['CoachFactOut'];
export type CoachProposal = Schemas['CoachProposalOut'];
export type CoachCleared = Schemas['CoachClearOut'];
export type FeedbackKind = Schemas['CoachFeedbackIn']['kind'];
export type ReportReason = NonNullable<Schemas['CoachFeedbackIn']['reason']>;
export type UndoKind = Schemas['CoachUndoIn']['type'];

export const coachKeys = {
  messages: ['coach', 'messages'] as const,
  memory: ['coach', 'memory'] as const,
  proposals: ['coach', 'proposals'] as const,
};

export const PAGE_SIZE = 30;

export const coachApi = {
  /** A page of history, oldest first, ending before `before` (now when null). */
  history: (before: string | null, client: ApiClient = api) =>
    client.get<CoachHistory>('/v1/coach/messages', { query: { before, limit: PAGE_SIZE } }),
  /** What arrived after a moment: how a reply cut off by the network is found again. */
  after: (after: string, client: ApiClient = api) =>
    client.get<CoachHistory>('/v1/coach/messages', { query: { after, limit: PAGE_SIZE } }),
  clear: (client: ApiClient = api) =>
    client.request<CoachCleared>('DELETE', '/v1/coach/messages', { body: { confirm: true } }),
  feedback: (messageId: string, body: { kind: FeedbackKind; reason?: ReportReason; note?: string }, client: ApiClient = api) =>
    client.request<void>('POST', `/v1/coach/messages/${messageId}/feedback`, { body }),
  memory: async (client: ApiClient = api) => (await client.get<Schemas['CoachMemoryOut']>('/v1/coach/memory')).facts,
  forget: (id: string, client: ApiClient = api) => client.request<void>('DELETE', `/v1/coach/memory/${id}`),
  undo: (type: UndoKind, id: string, client: ApiClient = api) =>
    client.request<void>('POST', '/v1/coach/undo', { body: { type, id } }),
  proposals: async (client: ApiClient = api) =>
    (await client.get<Schemas['CoachProposalsOut']>('/v1/coach/proposals')).proposals,
  decide: (id: string, decision: 'accept' | 'decline' | 'undo', client: ApiClient = api) =>
    client.request<CoachProposal>('POST', `/v1/coach/proposals/${id}/${decision}`),
  confirmAge: (birthDate: string, client: ApiClient = api) =>
    client.request<Schemas['AgeConfirmationOut']>('POST', '/v1/coach/age-confirmation', { body: { birth_date: birthDate } }),
};

export type History = InfiniteData<CoachHistory>;

/** The history, newest page first; `messagesOf` turns it into one list, oldest first. */
export function useCoachHistory() {
  return useInfiniteQuery({
    queryKey: coachKeys.messages,
    queryFn: ({ pageParam }) => coachApi.history(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_before,
    staleTime: Infinity,
  });
}

export function messagesOf(history: History | undefined): CoachMessage[] {
  if (!history) return [];
  return [...history.pages].reverse().flatMap((p) => p.messages);
}

/** Add messages the stream finished to the newest page, once each. */
export function appendMessages(queryClient: QueryClient, messages: CoachMessage[]): void {
  queryClient.setQueryData<History>(coachKeys.messages, (old) => {
    if (!old) return old;
    const seen = new Set(old.pages.flatMap((p) => p.messages.map((m) => m.id)));
    const fresh = messages.filter((m) => !seen.has(m.id));
    if (fresh.length === 0) return old;
    const [newest, ...rest] = old.pages;
    return { ...old, pages: [{ ...newest!, messages: [...newest!.messages, ...fresh] }, ...rest] };
  });
}

export function useCoachMemory() {
  return useQuery({ queryKey: coachKeys.memory, queryFn: () => coachApi.memory(), staleTime: 60_000 });
}

export function useProposals() {
  return useQuery({ queryKey: coachKeys.proposals, queryFn: () => coachApi.proposals(), staleTime: 30_000 });
}

// ---- chips ----

const UNDO_KINDS: ReadonlySet<string> = new Set<UndoKind>([
  'weight_logged', 'injury_recorded', 'injury_resolved', 'food_exclusion_recorded', 'memory_saved',
]);

export type Chip =
  | { kind: 'saved'; type: UndoKind; id: string; summary: string; undoUntil: string | null }
  | { kind: 'proposed'; proposalId: string; summary: string }
  | { kind: 'note'; id: string; summary: string };

const str = (v: unknown): string | null => (typeof v === 'string' && v.length > 0 ? v : null);

/** What a tool's `action` shows under the reply; safety events show no chip (the reply is the
 *  template itself). Unknown actions from a newer server are skipped, not crashed on. */
export function toChip(action: Record<string, unknown>): Chip | null {
  const type = str(action.type);
  const summary = str(action.summary);
  if (!type || !summary) return null;
  if (type === 'plan_change_proposed' || type === 'target_change_proposed') {
    const proposalId = str(action.proposal_id);
    return proposalId ? { kind: 'proposed', proposalId, summary } : null;
  }
  const id = str(action.id);
  if (!id) return null;
  if (UNDO_KINDS.has(type)) {
    return { kind: 'saved', type: type as UndoKind, id, summary, undoUntil: str(action.undo_until) };
  }
  return { kind: 'note', id, summary };
}

export function chipsOf(actions: readonly Record<string, unknown>[]): Chip[] {
  return actions.map(toChip).filter((c): c is Chip => c !== null);
}

/** The free plan's meter: messages left today, or null when there's no meter to show (Pro). */
export function messagesLeft(usage: { used: number; limit: number | null; bonus: number } | null | undefined): number | null {
  if (!usage || usage.limit == null) return null;
  return Math.max(0, usage.limit + usage.bonus - usage.used);
}
