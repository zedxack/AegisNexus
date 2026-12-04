import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router";
import type { Note } from "../lib/notes";

/** CSS custom properties through the style object (CSSOM, allowed by the CSP). */
export const vars = (v: Record<string, string>): CSSProperties => v as CSSProperties;

const TILTS = ["-1.2deg", "0.8deg", "-0.6deg", "1.4deg"];

export function StickyNote({ note, index }: { note: Note; index: number }) {
  const style = vars({ "--tilt": TILTS[index % TILTS.length] as string });
  const body = (
    <>
      <span className="tag">{note.tag}</span>
      <span className="t">{note.title}</span>
      <span className="b">{note.body}</span>
    </>
  );
  return note.href
    ? <Link className={`sticky lift ${note.tone}`} style={style} to={note.href}>{body}</Link>
    : <div className={`sticky ${note.tone}`} style={style}>{body}</div>;
}

export const Dymo = ({ children, size, ghost }: { children: ReactNode; size?: "lg"; ghost?: boolean }) =>
  <span className={`dymo ${size ?? ""} ${ghost ? "ghost" : ""}`}>{children}</span>;

export type Ink = "ok" | "crit" | "warn" | "mute" | "blue";
export const Stamp = ({ ink, children, small, rot }: { ink: Ink; children: ReactNode; small?: boolean; rot?: string }) =>
  <span className={`stamp ${ink} ${small ? "sm" : ""}`} style={rot ? vars({ "--rot": rot }) : undefined}>{children}</span>;

export const Lcd = ({ children, amber, xl, label }: { children: ReactNode; amber?: boolean; xl?: boolean; label?: string }) =>
  <span className={`lcd ${amber ? "amber" : ""} ${xl ? "xl" : ""}`} aria-label={label}>{children}</span>;

export type LedState = "on" | "off" | "amber" | "red";
export const Led = ({ state, pulse, lg }: { state: LedState; pulse?: boolean; lg?: boolean }) =>
  <span aria-hidden="true" className={`led ${state === "off" ? "" : state} ${pulse ? "pulse" : ""} ${lg ? "lg" : ""}`} />;

/** Lined ledger paper with a red margin. */
export function Ledger({ title, note, label, children }: { title: string; note?: ReactNode; label?: string; children: ReactNode }) {
  return (
    <section className="ledger" aria-label={label ?? title}>
      <div className="spread"><h2>{title}</h2>{note && <span className="hand" style={{ fontSize: 20, color: "var(--muted)" }}>{note}</span>}</div>
      {children}
    </section>
  );
}

/** Continuous-form greenbar printout (tractor holes on both sides). */
export function GreenbarPrintout({ title, right, label, children }: { title: string; right?: ReactNode; label?: string; children: ReactNode }) {
  return (
    <section className="greenbar" aria-label={label ?? title}>
      <div className="head"><span>{title}</span>{right && <span>{right}</span>}</div>
      {children}
    </section>
  );
}

/** Wooden frame + cork; children are the pinned columns. */
export function CorkBoard({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="board-frame" aria-label={label}>
      <div className="cork">{children}</div>
    </section>
  );
}
