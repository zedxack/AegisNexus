// /api/v1/assistant (docs/api.md): shapes, reads, decisions and the streamed question.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createSseParser } from "../lib/sse";
import { deleteJson, getJson, postJson, postStream } from "./client";

export interface AssistantStatus {
  name: string; enabled: boolean; state: "off" | "ready" | "paused" | "not_ready"; model_up: boolean; busy: boolean;
  /** the optional speech service is switched on and answers (ADR 0012) */
  voice: boolean;
}
export interface SessionRow { id: string; channel: string; created_at: string; last_activity_at: string; title: string | null; questions: number }
export interface Flag { flag: string; values?: unknown[]; value?: unknown; ids?: string[]; hosts?: string[]; blocks?: string[] }
export interface Hypothesis { cause_class: string; confidence: string; evidence: { block: string; fact: string }[] }
export interface StepRow { n: number; tool: string; args: Record<string, unknown>; outcome: string; block_id: string | null; rows: string | null; text: string | null }
export interface Metrics { total_s?: number; hypotheses?: Hypothesis[] | null; missing_data?: string[] | null; insufficient_data?: boolean }
export interface Feedback { rating: "up" | "down"; correction: string | null }
export interface Message {
  id: string; role: "user" | "assistant"; content: string; status: string | null; citations: string[]; flags: Flag[];
  steps: StepRow[]; metrics: Metrics; created_at: string; feedback: Feedback | null;
}
export interface Proposal {
  id: string; message_id: string | null; status: "pending" | "accepted" | "rejected" | "expired"; playbook_key: string;
  hostname: string; reason: string; outcome: string | null; action_id: string | null; created_at: string; expires_at: string;
}
export interface Session { id: string; messages: Message[]; proposals: Proposal[] }
export interface Done {
  message_id: string | null; session_id: string; status: string; answer: string; citations: string[]; flags: Flag[];
  insufficient_data: boolean; hypotheses: Hypothesis[] | null; missing_data: string[] | null; metrics: Metrics;
  steps: { n: number; tool: string; args: Record<string, unknown>; outcome: string; block: string | null; rows: string | null }[];
  proposals: string[]; blocks: Record<string, string>;
}
export type AskEvent =
  | { kind: "status"; data: { state: "queued" | "started"; label: string } }
  | { kind: "step"; data: { n: number; tool: string; label: string; args: Record<string, unknown>; duplicate: boolean; auto?: boolean } }
  | { kind: "token"; data: { text: string } }
  | { kind: "done"; data: Done };

export const useAssistantStatus = () =>
  useQuery({ queryKey: ["assistant", "status"], queryFn: ({ signal }) => getJson<AssistantStatus>("/assistant-status", signal), refetchInterval: 10_000 });

export const useSessions = (enabled: boolean) =>
  useQuery({ queryKey: ["assistant", "sessions"], queryFn: ({ signal }) => getJson<SessionRow[]>("/assistant/sessions", signal), enabled });

export const useSession = (id: string | null, enabled: boolean) =>
  useQuery({
    queryKey: ["assistant", "session", id],
    queryFn: ({ signal }) => getJson<Session>(`/assistant/sessions/${encodeURIComponent(id as string)}`, signal),
    enabled: enabled && id !== null,
  });

export interface Accepted { status: string; outcome?: string; action_id?: string | null; action_status?: string | null; risk_level?: string; note?: string | null }

/** Accepting a proposal is NOT an approval: an L3 action still waits for decide(). */
export function useProposalDecision() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, verb }: { id: string; verb: "accept" | "reject" }) => postJson<Accepted>(`/assistant/proposals/${id}/${verb}`),
    onSettled: () => { void qc.invalidateQueries(); },
  });
}

export function useDeleteSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteJson(`/assistant/sessions/${encodeURIComponent(id)}`),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["assistant"] }); },
  });
}

/** Speech to text. The result is a draft for the question box, not a question. */
export const transcribe = (wav: Blob): Promise<{ text: string; audio_s: number; took_s: number }> => postJson("/assistant/transcribe", wav);

/** One of the user's own stored answers, read aloud (raw samples, streamed). */
export const speech = (messageId: string, signal: AbortSignal): Promise<Response> =>
  postStream(`/assistant/messages/${encodeURIComponent(messageId)}/speech`, {}, signal);

export type Phrase = "hello" | "listening" | "checking" | "unclear" | "failed" | "bye";
export const phrase = (key: Phrase, signal: AbortSignal): Promise<Response> => postStream(`/assistant/phrases/${key}/speech`, {}, signal);

/** One clip of a conversation. `named`: it counts only with the assistant's name in it. */
export const listen = (wav: Blob, named: boolean): Promise<{ event: "nothing" | "called" | "stop" | "question"; text: string }> =>
  postJson(`/assistant/listen?named=${named}`, wav);

export function useFeedback() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { message_id: string; rating: "up" | "down"; correction?: string }) =>
      postJson<{ id: string; rating: "up" | "down"; knowledge: "created" | "updated" | "too_long" | "limit" | "skipped" | null }>("/assistant/feedback", body),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["assistant", "session"] }); },
  });
}

/** Posts the question and hands every server-sent event to `onEvent`. Throws ApiError before the
 *  stream starts (404 off, 429 busy/limit, 503 paused). Resolves when the server closes. */
export async function streamAsk(question: string, sessionId: string | null, onEvent: (e: AskEvent) => void, signal: AbortSignal): Promise<void> {
  const res = await postStream("/assistant/ask", { question, ...(sessionId ? { session_id: sessionId } : {}) }, signal);
  if (!res.body) throw new Error("no response body");
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parse = createSseParser();
  for (;;) {
    const { done, value } = await reader.read();
    const chunk = done ? decoder.decode() : decoder.decode(value, { stream: true });
    for (const ev of parse(chunk)) onEvent({ kind: ev.event, data: JSON.parse(ev.data) } as AskEvent);
    if (done) return;
  }
}
