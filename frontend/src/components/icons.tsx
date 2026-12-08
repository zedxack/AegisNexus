// Line icons from docs/design/v2 (decorative: always aria-hidden).
const P = { width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, "aria-hidden": true } as const;

export const Icon = {
  overview: () => <svg {...P}><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></svg>,
  servers: () => <svg {...P}><rect x="3" y="4" width="18" height="7" rx="1.5" /><rect x="3" y="13" width="18" height="7" rx="1.5" /><path d="M7 7.5h.01M7 16.5h.01" /></svg>,
  bell: () => <svg {...P}><path d="M12 3a6 6 0 0 0-6 6v5l-2 3h16l-2-3V9a6 6 0 0 0-6-6z" /><path d="M10 20a2 2 0 0 0 4 0" /></svg>,
  bolt: () => <svg {...P}><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg>,
  clipboard: () => <svg {...P}><rect x="5" y="4" width="14" height="17" rx="2" /><path d="M9 4V3h6v1M9 10h6M9 14h6M9 18h4" /></svg>,
  shield: () => <svg {...P}><path d="M12 3 20 6v6c0 5-3.4 8-8 9-4.6-1-8-4-8-9V6z" /></svg>,
  flask: () => <svg {...P}><path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6a2 2 0 0 0 1.7-3l-5-9V3" /></svg>,
  timer: () => <svg {...P} width={16} height={16} strokeWidth={1.9}><circle cx="12" cy="13" r="8" /><path d="M12 9v4l2.5 2M9 2h6" /></svg>,
  wrench: () => <svg {...P} width={16} height={16} strokeWidth={1.9}><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.4 2.4-2.6-.4-.4-2.6z" /></svg>,
  pulse: () => <svg {...P} width={16} height={16} strokeWidth={1.9}><path d="M3 12h3l3-7 4 14 3-7h5" /></svg>,
  bellOff: () => <svg {...P} width={16} height={16} strokeWidth={1.9}><path d="M12 3a6 6 0 0 0-6 6v5l-2 3h16l-2-3V9a6 6 0 0 0-6-6z" /><path d="M3 3l18 18" /></svg>,
  menu: () => <svg {...P} width={20} height={20}><path d="M4 7h16M4 12h16M4 17h16" /></svg>,
};

export function Logo({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 3 20 6v6c0 5-3.4 8-8 9-4.6-1-8-4-8-9V6z" fill="none" stroke="#5B4510" strokeWidth="2" />
      <path d="M8 12.5h2.5l1.5-3.5 2 6 1.5-2.5H17" fill="none" stroke="#5B4510" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Paperclip on the summary sheet (decorative). */
export const Paperclip = () => (
  <svg className="paperclip" aria-hidden="true" width="26" height="62" viewBox="0 0 26 62">
    <path d="M8 54V12a5 5 0 0 1 10 0v38a8 8 0 0 1-16 0V16" fill="none" stroke="#8E949C" strokeWidth="2.6" strokeLinecap="round" />
  </svg>
);
