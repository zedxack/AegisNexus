import { createContext, useContext } from "react";
import type { LiveTurn } from "../../lib/assistant";

export interface Assistant {
  live: LiveTurn | null;
  busy: boolean;
  /** Resolves with the finished turn; null when another question is running. */
  ask: (question: string, sessionId: string | null) => Promise<LiveTurn | null>;
  dismiss: () => void;
}
export const AssistantCtx = createContext<Assistant | null>(null);

export function useAssistant(): Assistant {
  const v = useContext(AssistantCtx);
  if (!v) throw new Error("useAssistant outside AssistantProvider");
  return v;
}
