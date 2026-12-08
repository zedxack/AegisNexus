import { useState, type FormEvent, type KeyboardEvent } from "react";
import { s } from "../../strings";

/** Question box: Enter sends, Shift+Enter breaks the line. */
export function Composer({ name, busy, disabled, initial = "", compact = false, onAsk }: {
  name: string; busy: boolean; disabled: boolean; initial?: string; compact?: boolean; onAsk: (q: string) => void;
}) {
  const [text, setText] = useState(initial);
  const send = (e?: FormEvent): void => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || busy || disabled) return;
    onAsk(q);
    setText("");
  };
  const onKey = (e: KeyboardEvent): void => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) send(e);
  };
  return (
    <form className="stack" style={{ gap: 6 }} onSubmit={send}>
      <div className="composer">
        <textarea className="input" rows={compact ? 1 : 2} maxLength={1000} aria-label={s.assistant.inputLabel(name)} placeholder={s.assistant.placeholder}
          value={text} disabled={disabled} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
        <button type="submit" className="btn primary" disabled={disabled || busy || !text.trim()}>{busy ? s.assistant.asking : s.assistant.ask}</button>
      </div>
      {!compact && <span className="tiny dim">{s.assistant.enterHint}</span>}
    </form>
  );
}
