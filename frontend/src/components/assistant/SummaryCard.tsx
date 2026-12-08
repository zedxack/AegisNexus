// The assistant card of the overview: ask, plus the newest question and answer.
import { Link, useNavigate } from "react-router";
import { useAssistantStatus, useSession, useSessions } from "../../api/assistant";
import { fromMessage } from "../../lib/assistant";
import { s } from "../../strings";
import { LoadingState } from "../ui";
import { Checks, Cites } from "./Answer";
import { Composer } from "./Composer";
import { useAssistant } from "./context";
import { StateNotice } from "./StateNotice";

export function SummaryCard() {
  const status = useAssistantStatus();
  const ready = status.data?.state === "ready";
  const sessions = useSessions(ready);
  const latest = sessions.data?.[0];
  const session = useSession(latest?.id ?? null, ready);
  const { ask, busy } = useAssistant();
  const nav = useNavigate();
  if (!status.data) return <LoadingState rows={1} h={160} />;
  const { name } = status.data;
  const msgs = session.data?.messages ?? [];
  const answer = [...msgs].reverse().find((m) => m.role === "assistant");
  const question = [...msgs].reverse().find((m) => m.role === "user");
  return (
    <section className="card" aria-label={name}>
      <div className="cardhead"><h2>{name}<span className="exp">{s.assistant.experimental}</span></h2><Link to="/assistant">{s.assistant.sessionsAll}</Link></div>
      <StateNotice status={status.data} />
      {ready && (
        <Composer name={name} compact busy={busy} disabled={false} onAsk={(q) => { void ask(q, null); nav("/assistant"); }} />
      )}
      {ready && question && <p className="small mute">{s.assistant.you}: {question.content}</p>}
      {ready && answer && (
        <div className="note stack" style={{ gap: 8 }}>
          <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{answer.content}</p>
          <Cites a={fromMessage(answer)} />
          <Checks a={fromMessage(answer)} />
        </div>
      )}
    </section>
  );
}
