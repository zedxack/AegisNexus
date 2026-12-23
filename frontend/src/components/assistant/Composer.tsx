import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { appendText } from "../../lib/voice";
import { s } from "../../strings";
import { MicButton } from "./Voice";

/** Question box: Enter sends, Shift+Enter breaks the line. */
export function Composer({ name, busy, disabled, initial = "", compact = false, voice = false, onAsk }: {
  name: string; busy: boolean; disabled: boolean; initial?: string; compact?: boolean; voice?: boolean; onAsk: (q: string) => void;
}) {
  const [text, setText] = useState(initial);
  const [note, setNote] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const send = (e?: FormEvent): void => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || busy || disabled) return;
    onAsk(q);
    setText("");
    setNote("");
  };
  const onKey = (e: KeyboardEvent): void => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) send(e);
  };
  return (
    <form className="stack" style={{ gap: 6 }} onSubmit={send}>
      <div className="composer">
        <textarea ref={box} className="input" rows={compact ? 1 : 2} maxLength={1000} aria-label={s.assistant.inputLabel(name)} placeholder={s.assistant.placeholder}
          value={text} disabled={disabled} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
        {voice && <MicButton disabled={disabled} onNote={setNote} onText={(heard) => { setText((t) => appendText(t, heard)); box.current?.focus(); }} />}
        <button type="submit" className="btn primary" disabled={disabled || busy || !text.trim()}>{busy ? s.assistant.asking : s.assistant.ask}</button>
      </div>
      {voice && <span className="tiny mute" role="status">{note}</span>}
      {!compact && <span className="tiny dim">{s.assistant.enterHint}</span>}
    </form>
  );
}
