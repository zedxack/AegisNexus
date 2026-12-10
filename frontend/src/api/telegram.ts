// /api/v1/telegram-link (docs/api.md): the signed-in user's own Telegram account.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteJson, getJson, postJson } from "./client";

export interface LinkStatus {
  linked: boolean; telegram_username: string | null; linked_at: string | null; command: string;
  /** false: no Telegram channel (the responder has no bot token), so no code can be used */
  available: boolean; reason: "not_configured" | "unknown" | null;
}
export interface LinkCode { code: string; expires_at: string }

const KEY = ["telegram-link"];

/** `waiting`: a code is on screen, so look often until the bot has used it. */
export const useTelegramLink = (waiting: boolean) =>
  useQuery({ queryKey: KEY, queryFn: ({ signal }) => getJson<LinkStatus>("/telegram-link", signal), refetchInterval: waiting ? 3_000 : false });

export const useLinkCode = () => useMutation({ mutationFn: () => postJson<LinkCode>("/telegram-link/code") });

export function useUnlink() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => deleteJson<{ revoked: boolean }>("/telegram-link"),
    onSettled: () => qc.invalidateQueries({ queryKey: KEY }),
  });
}
