// Microphone and "read aloud" of the assistant page (ADR 0012). Speech only fills the question box:
// the user reads the text, corrects it and sends it.
import { useEffect, useRef, useState } from "react";
import { speech, transcribe } from "../../api/assistant";
import { ApiError } from "../../api/client";
import { canRecord, clipToWav, hush, play, record, type Recording } from "../../lib/voice";
import { s } from "../../strings";
import { Icon } from "../icons";
import { useAssistant } from "./context";

const v = s.assistant.voice;

export function reason(e: unknown): string {
  if (e instanceof DOMException && e.name === "NotAllowedError") return v.denied;
  if (e instanceof DOMException && e.name === "NotFoundError") return v.noMicrophone;
  if (e instanceof ApiError && e.status === 429) return v.limit;
  if (e instanceof ApiError && e.status === 503) return v.unavailable;
  if (e instanceof ApiError && e.status === 422) return v.tooShort;
  return v.failed;
}

export function MicButton({ disabled, onText, onNote }: { disabled: boolean; onText: (text: string) => void; onNote: (note: string) => void }) {
  const { talking } = useAssistant();
  const [state, setState] = useState<"idle" | "opening" | "recording" | "reading">("idle");
  const recording = useRef<Recording | null>(null);
  const gone = useRef(false);
  useEffect(() => { gone.current = false; return () => { gone.current = true; recording.current?.cancel(); }; }, []);

  const start = async (): Promise<void> => {
    hush(); // the microphone must not hear an answer being read aloud
    setState("opening");
    onNote("");
    try {
      const r = await record();
      recording.current = r;
      if (gone.current) r.cancel();
      else { setState("recording"); onNote(v.listening); }
      const clip = await r.clip;
      if (!clip || gone.current) return;
      setState("reading");
      onNote(v.reading);
      const { text } = await transcribe(await clipToWav(clip));
      if (gone.current) return;
      onNote(text ? v.check : v.silence);
      if (text) onText(text);
    } catch (e) {
      if (!gone.current) onNote(reason(e));
    } finally {
      recording.current = null;
      if (!gone.current) setState("idle");
    }
  };

  const on = state === "recording";
  return (
    <button type="button" className={`btn mic ${on ? "danger" : "ghost"}`} aria-label={on ? v.stop : v.speak} title={on ? v.stop : v.speak} aria-pressed={on}
      disabled={!on && (disabled || talking || state !== "idle" || !canRecord())} onClick={() => { if (on) recording.current?.stop(); else void start(); }}>
      {state === "reading" || state === "opening" ? <span className="spinner" aria-hidden="true" /> : on ? <Icon.stop /> : <Icon.mic />}
    </button>
  );
}

export function SpeakButton({ messageId }: { messageId: string }) {
  const { talking } = useAssistant();
  const [state, setState] = useState<"idle" | "loading" | "playing">("idle");
  const [note, setNote] = useState("");
  const gone = useRef(false);
  const mine = useRef(false); // a sound of this button, not of the conversation
  useEffect(() => { gone.current = false; return () => { gone.current = true; if (mine.current) hush(); }; }, []);

  const start = async (): Promise<void> => {
    setState("loading");
    setNote("");
    mine.current = true;
    try {
      await play((signal) => speech(messageId, signal), () => setState("playing"), () => { mine.current = false; if (!gone.current) setState("idle"); });
    } catch (e) {
      if (!gone.current) setNote(e instanceof ApiError && e.status === 422 ? v.nothingToRead : reason(e));
    }
  };
  return (
    <>
      <button type="button" className="btn ghost" aria-pressed={state === "playing"} disabled={talking || state === "loading"} onClick={() => { if (state === "playing") hush(); else void start(); }}>
        {state === "loading" ? <span className="spinner" aria-hidden="true" /> : state === "playing" ? <Icon.stop /> : <Icon.sound />}
        {state === "playing" ? v.stopReading : v.readAloud}
      </button>
      {note && <span className="tiny tone-warn" role="alert">{note}</span>}
    </>
  );
}
