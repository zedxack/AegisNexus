// Hands-free conversation (ADR 0012): the user switches it on, says the assistant's name and asks;
// the answer is read aloud. It only asks: a proposal in an answer is still accepted by hand.
import { useCallback, useEffect, useRef, useState } from "react";
import { listen, phrase, speech, type Phrase } from "../../api/assistant";
import { ApiError } from "../../api/client";
import type { LiveTurn } from "../../lib/assistant";
import { openEar, type Ear } from "../../lib/ear";
import { canRecord, hush, play, unlock } from "../../lib/voice";
import { s } from "../../strings";
import { Card } from "../ui";
import { useAssistant } from "./context";
import { reason } from "./Voice";

const v = s.assistant.conversation;
const FOLLOW_UP_MS = 8000; // after an answer the next question needs no name
const CHANGE_MIND_MS = 1500; // the recognised question is on screen before it is sent
const SLOW_MS = 2500; // then "Tekshiryapman." is said
export type Stage = "off" | "opening" | "waiting" | "listening" | "recognising" | "asking" | "thinking" | "speaking";

const wait = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));
/** Resolves when the sound is over; a phrase that cannot be played does not stop the talk. */
const say = (load: (signal: AbortSignal) => Promise<Response>): Promise<void> =>
  new Promise((resolve) => { play(load, () => undefined, resolve).catch(() => resolve()); });
const sayPhrase = (key: Phrase): Promise<void> => say((signal) => phrase(key, signal));

export function Conversation({ name, disabled, onAsk }: { name: string; disabled: boolean; onAsk: (question: string) => Promise<LiveTurn | null> }) {
  const { setTalking } = useAssistant();
  const [stage, setStage] = useState<Stage>("off");
  const [question, setQuestion] = useState("");
  const [note, setNote] = useState("");
  const ear = useRef<Ear | null>(null);
  const run = useRef(0); // the talk that is on; a finished one must not touch the page
  const slow = useRef<ReturnType<typeof setTimeout>>(undefined);
  const dropped = useRef(false);
  const orb = useRef<HTMLSpanElement>(null);
  const ask = useRef(onAsk);
  useEffect(() => { ask.current = onAsk; }, [onAsk]);

  const quit = useCallback((): void => {
    run.current++;
    if (ear.current) hush();
    clearTimeout(slow.current);
    ear.current?.close();
    ear.current = null;
    setTalking(false);
  }, [setTalking]);
  useEffect(() => quit, [quit]);
  const end = (): void => { quit(); setStage("off"); setQuestion(""); };

  const answer = async (text: string, on: () => boolean): Promise<void> => {
    setStage("thinking");
    slow.current = setTimeout(() => { void sayPhrase("checking"); }, SLOW_MS);
    const turn = await ask.current(text);
    if (!on()) return;
    clearTimeout(slow.current);
    setStage("speaking");
    const id = turn?.phase === "done" ? turn.answer.messageId : null;
    await (id ? say((signal) => speech(id, signal)) : sayPhrase("failed"));
  };

  const start = async (): Promise<void> => {
    const me = ++run.current;
    const on = (): boolean => run.current === me;
    setTalking(true);
    setNote("");
    setStage("opening");
    try {
      unlock();
      const mic = await openEar((level) => orb.current?.style.setProperty("--level", String(Math.min(1, level * 8))));
      if (!on()) { mic.close(); return; }
      ear.current = mic;
      setStage("speaking");
      await sayPhrase("hello");
      let until = 0; // up to this moment a question needs no name; noise does not extend it
      while (on()) {
        const left = until - performance.now();
        const named = left <= 0;
        setStage(named ? "waiting" : "listening");
        const clip = await mic.next(named ? undefined : left);
        if (!on()) return;
        if (!clip) continue;
        setStage("recognising");
        let got;
        try {
          got = await listen(clip, named);
        } catch (e) {
          if (!(e instanceof ApiError) || (e.status !== 422 && e.retryAfter === null)) throw e;
          await wait((e.retryAfter ?? 0) * 1000); // busy; 422: the clip was too short
          continue;
        }
        if (!on()) return;
        if (got.event === "nothing") continue;
        if (got.event === "question") {
          dropped.current = false;
          setQuestion(got.text);
          setStage("asking");
          await wait(CHANGE_MIND_MS);
          if (!on()) return;
          until = 0; // a dropped question was perhaps not for the assistant
          if (!dropped.current) {
            await answer(got.text, on);
            until = performance.now() + FOLLOW_UP_MS;
          }
          if (!on()) return;
          setQuestion("");
        } else {
          setStage("speaking");
          await sayPhrase(got.event === "called" ? "listening" : "bye");
          until = got.event === "called" ? performance.now() + FOLLOW_UP_MS : 0;
        }
      }
    } catch (e) {
      if (!on()) return;
      end();
      setNote(reason(e));
    }
  };

  const off = stage === "off";
  return (
    <Card title={v.title(name)}>
      <div className="talk">
        <span ref={orb} className={`orb ${stage}`} aria-hidden="true" />
        <div className="grow">
          <p role="status">{off ? v.off(name) : v.stages(name)[stage]}</p>
          {question && <p className="small mute">{s.assistant.you}: {question}</p>}
          {note && <p className="small tone-warn" role="alert">{note}</p>}
        </div>
        {stage === "asking" && <button type="button" className="btn ghost" onClick={() => { dropped.current = true; setQuestion(""); }}>{v.drop}</button>}
        {stage === "speaking" && <button type="button" className="btn ghost" onClick={hush}>{v.hush}</button>}
        <button type="button" className={`btn ${off ? "primary" : "danger"}`} disabled={off && (disabled || !canRecord())} onClick={() => { if (off) void start(); else end(); }}>
          {off ? v.start(name) : v.stop}
        </button>
      </div>
    </Card>
  );
}
