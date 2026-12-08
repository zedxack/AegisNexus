import { createContext, useContext } from "react";
import type { LiveTurn } from "../../lib/assistant";

export interface Assistant {
  live: LiveTurn | null;
  busy: boolean;
  ask: (question: string, sessionId: string | null) => Promise<void>;
  dismiss: () => void;
}
export const AssistantCtx = createContext<Assistant | null>(null);

export function useAssistant(): Assistant {
  const v = useContext(AssistantCtx);
  if (!v) throw new Error("useAssistant outside AssistantProvider");
  return v;
}
