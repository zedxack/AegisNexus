import { useId, useRef, useState, type KeyboardEvent } from "react";
import { s } from "../strings";

/** A dangerous action under a clear acrylic cover: the key is disabled (and out of the tab order)
 *  until the cover is opened. Keyboard: Tab to the cover, Enter, Tab to the key, Enter; Escape
 *  closes an open cover. After a press (or Escape) focus returns to the cover, never to <body>. */
export function GuardedButton({ label, busyLabel, busy, onPress, small }: { label: string; busyLabel: string; busy: boolean; onPress: () => void; small?: boolean }) {
  const [open, setOpen] = useState(false);
  const cover = useRef<HTMLButtonElement>(null);
  const hint = useId();
  const close = (): void => { setOpen(false); cover.current?.focus(); };
  const onEsc = (e: KeyboardEvent): void => { if (e.key === "Escape" && open) { e.stopPropagation(); close(); } };
  return (
    <>
      <div className={`guard ${small ? "sm" : ""}`}>
        {/* open cover: pointer-events none (CSS), so the flipped-up strip never swallows a tap on the key */}
        <button ref={cover} type="button" className="cover on-dark" aria-expanded={open} aria-label={open ? s.guard.close(label) : s.guard.open(label)}
          aria-describedby={hint} onKeyDown={onEsc} onClick={() => setOpen((v) => !v)}>
          <span aria-hidden="true">{open ? "" : s.guard.openText}</span>
        </button>
        <button type="button" className="brass press" disabled={!open || busy} onKeyDown={onEsc} onClick={() => { onPress(); close(); }}>
          {busy ? busyLabel : label}
        </button>
      </div>
      <span id={hint} className="tiny desk-only" style={{ textAlign: "center" }}>{s.guard.hint}</span>
    </>
  );
}
