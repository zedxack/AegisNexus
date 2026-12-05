import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson, getText, postJson, putJson } from "./client";
import type {
  ActionDetail, ActionRow, DecisionResult, Experiment, IncidentDetail, IncidentRow, Overview,
  Playbook, Protections, Autoremediation, Series, ServerDetail, ServerRow,
} from "./types";

const POLL = 15_000; // metrics arrive every 15 s; SSE only announces alert/incident/action changes

export const useOverview = () =>
  useQuery({ queryKey: ["overview"], queryFn: ({ signal }) => getJson<Overview>("/overview", signal), refetchInterval: POLL });

export const useServers = () =>
  useQuery({ queryKey: ["servers"], queryFn: ({ signal }) => getJson<ServerRow[]>("/servers", signal), refetchInterval: POLL });

export const useServer = (hostname: string) =>
  useQuery({
    queryKey: ["server", hostname], queryFn: ({ signal }) => getJson<ServerDetail>(`/servers/${encodeURIComponent(hostname)}`, signal),
    enabled: hostname !== "", refetchInterval: POLL, retry: (n, e) => !(e as { status?: number }).status && n < 2,
  });

export const useSeries = (hostname: string | undefined, metric: string | undefined, label: string, range: string) =>
  useQuery({
    queryKey: ["series", hostname, metric, label, range],
    queryFn: ({ signal }) =>
      getJson<Series>(`/servers/${encodeURIComponent(hostname as string)}/series?metric=${encodeURIComponent(metric as string)}&label=${encodeURIComponent(label)}&range=${range}`, signal),
    enabled: Boolean(hostname && metric), refetchInterval: POLL * 2, placeholderData: keepPreviousData,
  });

/** List pages are newest-first. Lists show 100 rows; "today" counts read COUNT_LIMIT (the API maximum,
 *  le=500) and use pageCoversSince() to show "N+" when even that page may be cut. */
export const COUNT_LIMIT = 500;
export const useIncidents = (status: string, limit = 100) =>
  useQuery({
    queryKey: ["incidents", status, limit],
    queryFn: ({ signal }) => getJson<IncidentRow[]>(`/incidents?limit=${limit}${status ? `&status=${status}` : ""}`, signal),
  });

export const useIncident = (id: string) =>
  useQuery({ queryKey: ["incident", id], queryFn: ({ signal }) => getJson<IncidentDetail>(`/incidents/${encodeURIComponent(id)}`, signal), refetchInterval: POLL, enabled: id !== "" });

export const useActions = (status: string, limit = 100) =>
  useQuery({
    queryKey: ["actions", status, limit],
    queryFn: ({ signal }) => getJson<ActionRow[]>(`/actions?limit=${limit}${status ? `&status=${status}` : ""}`, signal),
  });

export const useAction = (id: string | undefined) =>
  useQuery({ queryKey: ["action", id], queryFn: ({ signal }) => getJson<ActionDetail>(`/actions/${id}`, signal), enabled: Boolean(id) });

export const usePlaybooks = () => useQuery({ queryKey: ["playbooks"], queryFn: ({ signal }) => getJson<Playbook[]>("/playbooks", signal) });

export const useProtections = () =>
  useQuery({ queryKey: ["protections"], queryFn: ({ signal }) => getJson<Protections>("/protections", signal), refetchInterval: POLL });

export const useExperiments = () => useQuery({ queryKey: ["experiments"], queryFn: ({ signal }) => getJson<Experiment[]>("/experiments", signal) });

export const useExperimentSummary = (name: string, enabled: boolean) =>
  useQuery({ queryKey: ["experiment", name], queryFn: ({ signal }) => getText(`/experiments/${encodeURIComponent(name)}`, signal), enabled, staleTime: Infinity });

export type Verb = "approve" | "reject" | "watch";

/** Approve / reject / watch go through the SAME server path as Telegram (decide()). */
export function useDecision() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, verb }: { id: string; verb: Verb }) => postJson<DecisionResult>(`/actions/${id}/${verb}`),
    onSettled: () => { void qc.invalidateQueries(); }, // 409 (already decided) must refresh too
  });
}

export function useKillSwitch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) => putJson<Autoremediation>("/autoremediation", { enabled }),
    onSettled: () => { void qc.invalidateQueries(); },
  });
}
