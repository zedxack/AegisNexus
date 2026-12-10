// /api/v1/assistant/knowledge (docs/api.md): approved operator knowledge (ADR 0011 T5).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteJson, getJson, postJson } from "./client";

export type KnowledgeState = "draft" | "approved" | "retired";
export interface KnowledgeRow {
  id: string; title: string; body: string; source: "feedback" | "postmortem" | "manual"; status: KnowledgeState;
  created_by: string; created_at: string; approved_by: string | null; approved_at: string | null;
  retired_by: string | null; retired_at: string | null; text_sha256: string; indexed: boolean;
}

export const KNOWLEDGE_LIMITS = { title: 120, body: 800 } as const;

export function useKnowledge(state: KnowledgeState | "") {
  return useQuery({
    queryKey: ["assistant", "knowledge", state],
    queryFn: ({ signal }) => getJson<KnowledgeRow[]>(`/assistant/knowledge${state ? `?state=${state}` : ""}`, signal),
  });
}

function useRefresh() {
  const qc = useQueryClient();
  return () => { void qc.invalidateQueries({ queryKey: ["assistant", "knowledge"] }); };
}

export function useProposeKnowledge() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (b: { title: string; body: string }) => postJson<KnowledgeRow>("/assistant/knowledge", b),
    onSuccess: refresh,
  });
}

export function useDecideKnowledge() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (v: { id: string; verb: "approve" | "retire"; sha?: string }) =>
      postJson<KnowledgeRow>(`/assistant/knowledge/${encodeURIComponent(v.id)}/${v.verb}`, v.sha ? { text_sha256: v.sha } : {}),
    onSuccess: refresh,
  });
}

export function useWithdrawKnowledge() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (id: string) => deleteJson(`/assistant/knowledge/${encodeURIComponent(id)}`),
    onSuccess: refresh,
  });
}
