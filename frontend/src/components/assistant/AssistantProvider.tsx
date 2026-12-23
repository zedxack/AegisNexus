// The question in flight lives here, above the routes: moving to another page does not abort it
// (an abort would make the server store an unfinished answer).
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { streamAsk } from "../../api/assistant";
import { ApiError } from "../../api/client";
import { applyEvent, askFailure, newTurn, type LiveTurn } from "../../lib/assistant";
import { AssistantCtx } from "./context";

export function AssistantProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [talking, setTalking] = useState(false);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);

  const ask = useCallback(async (question: string, sessionId: string | null): Promise<LiveTurn | null> => {
    if (abort.current) return null; // one question at a time (the server enforces it too: 429)
    const ctl = new AbortController();
    abort.current = ctl;
    let turn = newTurn(question, sessionId);
    const release = (): void => { if (abort.current === ctl) abort.current = null; };
    const put = (next: LiveTurn): void => {
      turn = next;
      if (next.phase === "done") release(); // the next question may be asked before the stream closes
      if (!ctl.signal.aborted) setLive(next);
    };
    put(turn);
    try {
      await streamAsk(question, sessionId, (e) => put(applyEvent(turn, e)), ctl.signal);
      if (turn.phase !== "done") put({ ...turn, phase: "failed", failure: { kind: "disconnected", detail: "" } });
    } catch (e) {
      const failure = e instanceof ApiError ? askFailure(e.status, e.message)
        : turn.phase === "queued" && turn.answer.steps.length === 0 ? askFailure(null, "") : { kind: "disconnected" as const, detail: "" };
      if (turn.phase !== "done") put({ ...turn, phase: "failed", failure });
    } finally {
      release();
      void qc.invalidateQueries({ queryKey: ["assistant"] });
    }
    return turn;
  }, [qc]);

  const dismiss = useCallback(() => { if (!abort.current) setLive(null); }, []);
  const busy = live !== null && (live.phase === "queued" || live.phase === "started");
  const value = useMemo(() => ({ live, busy, ask, dismiss, talking, setTalking }), [live, busy, ask, dismiss, talking]);
  return <AssistantCtx.Provider value={value}>{children}</AssistantCtx.Provider>;
}
