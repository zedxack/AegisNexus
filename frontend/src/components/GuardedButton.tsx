import { useId, useState } from "react";
import { s } from "../strings";

/** A dangerous action under a clear acrylic cover: the key is disabled (and out of the tab order)
 *  until the cover is opened. Keyboard: Tab to the cover, Enter, Tab to the key, Enter. */
export function GuardedButton({ label, busyLabel, busy, onPress, small }: { label: string; busyLabel: string; busy: boolean; onPress: () => void; small?: boolean }) {
  const [open, setOpen] = useState(false);
  const hint = useId();
  return (
    <>
      <div className={`guard ${small ? "sm" : ""}`}>
        <button type="button" className="cover on-dark" aria-expanded={open} aria-label={open ? s.guard.close : s.guard.open}
          aria-describedby={hint} onClick={() => setOpen((v) => !v)}>
          <span aria-hidden="true">{open ? "" : s.guard.openText}</span>
        </button>
        <button type="button" className="brass press" disabled={!open || busy} onClick={() => { onPress(); setOpen(false); }}>
          {busy ? busyLabel : label}
        </button>
      </div>
      <span id={hint} className="tiny" style={{ textAlign: "center" }}>{s.guard.hint}</span>
    </>
  );
}
