// Line icons of docs/design/v3 (decorative: always aria-hidden, a text label stands next to them).
const P = { width: 16, height: 16, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true } as const;

export const Icon = {
  overview: () => <svg {...P}><path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z" /></svg>,
  servers: () => <svg {...P}><path d="M3 4h18v6H3zM3 14h18v6H3zM7 7h.01M7 17h.01" /></svg>,
  incidents: () => <svg {...P}><path d="M12 3l10 18H2zM12 10v5M12 18h.01" /></svg>,
  actions: () => <svg {...P}><path d="M6 4l14 8-14 8z" /></svg>,
  playbooks: () => <svg {...P}><path d="M4 4h11a4 4 0 0 1 4 4v12H8a4 4 0 0 1-4-4zM8 4v12" /></svg>,
  protections: () => <svg {...P}><path d="M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6z" /></svg>,
  experiments: () => <svg {...P}><path d="M9 2h6M10 2v6L4 20h16L14 8V2" /></svg>,
  chat: () => <svg {...P}><path d="M4 5h16v11H9l-5 4z" /></svg>,
  more: () => <svg {...P}><path d="M5 12h.01M12 12h.01M19 12h.01" /></svg>,
  logout: () => <svg {...P}><path d="M9 4H4v16h5M16 8l4 4-4 4M20 12H9" /></svg>,
  mic: () => <svg {...P}><path d="M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM5 11a7 7 0 0 0 14 0M12 18v3" /></svg>,
  stop: () => <svg {...P}><path d="M7 7h10v10H7z" /></svg>,
  sound: () => <svg {...P}><path d="M4 9v6h4l5 4V5L8 9zM17 9a4 4 0 0 1 0 6" /></svg>,
  check: () => <svg {...P} width={12} height={12} strokeWidth={3}><path d="M4 12l5 5L20 6" /></svg>,
  cross: () => <svg {...P} width={12} height={12} strokeWidth={3}><path d="M6 6l12 12M18 6L6 18" /></svg>,
};
