import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";
import { useState } from "react";
import { ApiError } from "../api/client";
import { useAssistantStatus, useDeleteSession, useSession, useSessions, type AssistantStatus, type SessionRow } from "../api/assistant";
import { useAuth } from "../auth/auth";
import { Answer } from "../components/assistant/Answer";
import { Composer } from "../components/assistant/Composer";
import { useAssistant } from "../components/assistant/context";
import { Conversation } from "../components/assistant/Conversation";
import { TelegramLink } from "../components/assistant/TelegramLink";
import { StateNotice } from "../components/assistant/StateNotice";
import { PageHead } from "../components/PageHead";
import { Async, Card, ConfirmDialog, EmptyState, LoadingState, Pill, usePageTitle } from "../components/ui";
import { fromMessage, type AskFailure, type LiveTurn } from "../lib/assistant";
import { dateAndTime } from "../lib/format";
import { s } from "../strings";

function Failure({ f }: { f: AskFailure }) {
  const [title, hint] =
    f.kind === "busy" ? [s.assistant.tooMany, s.assistant.tooManyHint(f.detail)]
    : f.kind === "paused" ? [s.assistant.askFailed, f.detail]
    : f.kind === "disconnected" ? [s.assistant.disconnected, ""]
    : [s.assistant.askFailed, f.detail];
  return <div className={`note ${f.kind === "busy" ? "warn" : "crit"}`} role="alert"><b>{title}</b>{hint && <><br /><span className="mute">{hint}</span></>}</div>;
}

function Question({ text, meta }: { text: string; meta: string }) {
  return <div className="question">{text}<span className="meta">{meta}</span></div>;
}

function Chat({ status, sessionId, initial, onSession }: { status: AssistantStatus; sessionId: string | null; initial: string; onSession: (id: string | null) => void }) {
  const { me } = useAuth();
  const { live, busy, ask, dismiss } = useAssistant();
  const ready = status.state === "ready";
  const q = useSession(sessionId, ready);
  const messages = q.data?.messages ?? [];
  const proposals = q.data?.proposals ?? [];
  // the running (or just finished) turn is shown until the stored session holds the same answer
  const stored = live?.answer.messageId != null && messages.some((m) => m.id === live.answer.messageId);
  const mine = live !== null && !stored && (live.sessionId === sessionId || (sessionId === null && live.sessionId === null));
  const newSession = live?.phase === "done" && sessionId === null ? live.sessionId : null;
  // a prefilled question (?q=) belongs to a new chat: a turn finished earlier must not replace it
  useEffect(() => { if (newSession && !initial) onSession(newSession); }, [newSession, initial, onSession]);
  // once the stored session shows the answer the turn is over; a later visit starts clean
  useEffect(() => { if (stored) dismiss(); }, [stored, dismiss]);
  // after a lost connection the server has stored the question and an unfinished answer
  const kept = mine && live?.failure != null && messages.at(-2)?.role === "user" && messages.at(-2)?.content === live.question;
  // while a turn runs in this session its question is already stored: do not show it twice
  const shown = mine && messages[messages.length - 1]?.role === "user" ? messages.slice(0, -1) : messages;
  const nothing = shown.length === 0 && !mine;

  const send = (text: string): Promise<LiveTurn | null> => {
    if (!busy) dismiss();
    if (initial) onSession(sessionId);
    return ask(text, sessionId);
  };

  return (
    <div className="chat">
      <StateNotice status={status} />
      {status.voice && <Conversation name={status.name} disabled={!ready} onAsk={send} />}
      <span className="sr-only" role="status">{live?.phase === "done" ? s.assistant.answerReady(status.name) : ""}</span>
      {sessionId !== null && q.isPending && ready && <LoadingState rows={2} />}
      {q.isError && <EmptyState title={s.states.errorTitle} hint={q.error.message} />}
      {shown.map((m) => m.role === "user"
        ? <Question key={m.id} text={m.content} meta={dateAndTime(m.created_at)} />
        : <Answer key={m.id} name={status.name} a={fromMessage(m)} proposals={proposals.filter((p) => p.message_id === m.id)} feedback={m.feedback} voice={status.voice} />)}
      {mine && live && (
        <>
          {!kept && <Question text={live.question} meta={me?.username ?? ""} />}
          {live.failure ? <Failure f={live.failure} />
            : <Answer name={status.name} a={live.answer} phase={live.phase === "queued" || live.phase === "started" ? live.phase : undefined} proposals={[]} feedback={null} />}
        </>
      )}
      {ready && nothing && sessionId === null && <EmptyState title={s.assistant.crumbNew} hint={s.assistant.placeholder} />}
      <Composer key={initial} name={status.name} initial={initial} voice={status.voice} busy={busy} disabled={!ready}
        onAsk={(text) => { void send(text); }} />
    </div>
  );
}

function Side({ status }: { status: AssistantStatus }) {
  const a = s.assistant;
  return (
    <aside className="stack assistant-side">
      <Card title={a.statusTitle(status.name)}>
        <div className="kv">
          <div><span>{a.stState}</span><span className={status.state === "ready" ? "tone-ok" : "tone-warn"}>{a.states[status.state] ?? status.state}</span></div>
          <div><span>{a.stModel}</span><span>{status.model_up ? a.modelUp : a.modelOff}</span></div>
          <div><span>{a.stQueue}</span><span>{status.busy ? a.queueBusy : a.queueFree}</span></div>
          <div><span>{a.stInternet}</span><span>{a.internet}</span></div>
          <div><span>{a.stAccess}</span><span>{a.access}</span></div>
        </div>
      </Card>
      <Card title={a.knowledgeLink}><Link className="btn ghost" to="/assistant/knowledge">{a.knowledgeOpen}</Link></Card>
      <TelegramLink name={status.name} />
      <Card title={a.canTitle}><ul className="bullets">{a.can.map((x) => <li key={x}>{x}</li>)}</ul></Card>
      <div className="card dashed small mute">{a.limits(status.name)}</div>
      {status.voice && <p className="tiny dim">{a.voice.credit}</p>}
    </aside>
  );
}

export function Assistant() {
  const status = useAssistantStatus();
  usePageTitle(status.data?.name ?? s.loading);
  const [params, setParams] = useSearchParams();
  const sessionId = params.get("s");
  const { live, busy, dismiss } = useAssistant();
  const ready = status.data?.state === "ready";
  const sessions = useSessions(ready);
  const open = (id: string | null): void => setParams(id ? { s: id } : {}, { replace: true });
  const current = sessions.data?.find((x) => x.id === sessionId);
  const remove = useDeleteSession();
  const [deleting, setDeleting] = useState<SessionRow | null>(null);
  const deleteError = remove.error instanceof ApiError && remove.error.status === 409 ? s.assistant.deleteBusy : remove.isError ? s.assistant.deleteFailed : null;

  return (
    <Async q={status} rows={3}>
      {(st) => (
        <>
          <PageHead title={<>{st.name}<span className="exp">{s.assistant.experimental}</span></>}
            crumb={`${st.name} / ${current?.title ?? (live && live.sessionId === sessionId ? live.question : s.assistant.crumbNew)}`}>
            {st.state === "ready" && <Pill tone={st.model_up ? (st.busy ? "warn" : "ok") : "crit"}>{st.model_up ? (st.busy ? s.assistant.busy : s.assistant.ready) : s.assistant.modelDown}</Pill>}
          </PageHead>
          <div className="assistant">
            <section className="card sessions" aria-label={s.assistant.sessions}>
              <button type="button" className="btn primary" style={{ width: "100%" }} disabled={busy} onClick={() => { dismiss(); open(null); }}>{s.assistant.newChat}</button>
              <h2 className="tiny dim">{s.assistant.sessions}</h2>
              {ready && sessions.isPending && <LoadingState rows={2} h={40} />}
              {sessions.data?.length === 0 && <p className="small mute">{s.assistant.noSessions}</p>}
              <ul>
                {sessions.data?.map((x) => (
                  <li key={x.id}>
                    <button type="button" className="item" aria-current={x.id === sessionId} onClick={() => open(x.id)}>
                      <span>{x.title ?? s.none}</span><span className="tiny dim">{dateAndTime(x.last_activity_at)} · {s.assistant.questions(x.questions)}</span>
                    </button>
                    <button type="button" className="btn ghost tiny" disabled={busy} aria-label={`${s.assistant.deleteChat}: ${x.title ?? s.none}`} onClick={() => { remove.reset(); setDeleting(x); }}>{s.assistant.deleteChat}</button>
                  </li>
                ))}
              </ul>
              {deleteError && <p className="small tone-crit" role="alert">{deleteError}</p>}
            </section>
            {deleting && (
              <ConfirmDialog title={s.assistant.deleteTitle} text={`${s.assistant.deleteText} (${deleting.title ?? s.none})`} confirm={s.assistant.deleteConfirm}
                cancel={s.assistant.deleteCancel} danger busy={remove.isPending} onCancel={() => setDeleting(null)}
                onConfirm={() => remove.mutate(deleting.id, { onSuccess: () => { if (deleting.id === sessionId) open(null); }, onSettled: () => setDeleting(null) })} />
            )}
            <Chat status={st} sessionId={sessionId} initial={params.get("q") ?? ""} onSession={open} />
            <Side status={st} />
          </div>
        </>
      )}
    </Async>
  );
}
