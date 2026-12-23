// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { Link } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { SummaryCard } from "../components/assistant/SummaryCard";
import { setup, type Routes } from "../test-utils";
import { Assistant } from "./Assistant";

const status = (over: object = {}) => ({ name: "Yordamchi-X", enabled: true, state: "ready", model_up: true, busy: false, ...over });
const unlinked = { linked: false, telegram_username: null, linked_at: null, command: "jarvis", available: true, reason: null };
const base: Routes = { "GET /assistant-status": status(), "GET /assistant/sessions": [], "GET /playbooks": [], "GET /telegram-link": unlinked };
const input = () => screen.getByRole("textbox", { name: "Yordamchi-Xga savol" });
const sse = (events: [string, object][]) => () =>
  new Response(events.map(([e, d], i) => `id: ${i + 1}\nevent: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join(""), { headers: { "Content-Type": "text/event-stream" } });
const proposal = { id: "p1", message_id: "m1", status: "pending", playbook_key: "kill_cpu_hog", hostname: "db-01", reason: "CPU yuqori", outcome: null, action_id: null, created_at: "", expires_at: "" };
const session = (feedback: object | null = null) => ({
  id: "s1", proposals: [proposal],
  messages: [
    { id: "q1", role: "user", content: "Nega CPU oshdi?", status: null, citations: [], flags: [], steps: [], metrics: {}, created_at: "2026-12-08T06:15:00Z", feedback: null },
    { id: "m1", role: "assistant", content: "CPU 92 %.", status: "ok", citations: ["d1"], flags: [], metrics: { total_s: 38 }, created_at: "2026-12-08T06:15:38Z", feedback,
      steps: [{ n: 1, tool: "list_alerts", args: { hostname: "db-01" }, outcome: "ok", block_id: "d1", rows: "1/1", text: '<data id="d1">\n{"tool":"list_alerts","ustunlar":"id|qoida|qiymat|chegara","qatorlar":1}\na91f|cpu_high|92.1%|90%\n</data>' }] },
  ],
});

// jsdom has no audio: the smallest browser objects the two buttons touch
type Played = { stopped: boolean; onended: (() => void) | null };
const speaker = { autoEnd: false, played: [] as Played[] }; // the page keeps one output for all its sounds
function browserAudio(autoEnd = false) {
  const track = { stop: vi.fn(), onended: null as (() => void) | null };
  const played: Played[] = [];
  Object.assign(speaker, { autoEnd, played });
  const microphone: { say: (level: number, seconds: number) => void } = { say: () => { throw new Error("closed"); } };
  const audio = { length: 16_000, numberOfChannels: 1, getChannelData: () => new Float32Array(16_000) };
  vi.stubGlobal("MediaRecorder", class {
    state = "inactive"; mimeType = "audio/webm";
    ondataavailable: ((e: { data: Blob }) => void) | null = null;
    onstop: (() => void) | null = null;
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; this.ondataavailable?.({ data: new Blob(["x"]) }); this.onstop?.(); }
  });
  vi.stubGlobal("OfflineAudioContext", class { decodeAudioData = () => Promise.resolve(audio); });
  vi.stubGlobal("AudioContext", class {
    state = "running"; currentTime = 0; destination = {};
    audioWorklet = { addModule: () => Promise.resolve() };
    createMediaStreamSource = () => ({ connect: (node: object) => node });
    createBuffer = (_: number, length: number) => ({ length, copyToChannel: vi.fn() });
    createBufferSource = () => {
      const n = { connect: vi.fn(), stopped: false, stop: () => { n.stopped = true; }, onended: null as (() => void) | null, start: () => { if (speaker.autoEnd) setTimeout(() => n.onended?.(), 5); } };
      speaker.played.push(n);
      return n;
    };
    resume = () => Promise.resolve();
    suspend = () => Promise.resolve();
    close = () => { this.state = "closed"; return Promise.resolve(); };
  });
  vi.stubGlobal("AudioWorkletNode", class {
    port: { onmessage: ((e: { data: Float32Array }) => void) | null } = { onmessage: null };
    connect = vi.fn();
    constructor() {
      microphone.say = (level, seconds) => { for (let i = 0; i < seconds * 50; i++) this.port.onmessage?.({ data: new Float32Array(320).fill(level) }); };
    }
  });
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator) as Navigator, { mediaDevices: { getUserMedia: () => Promise.resolve({ getTracks: () => [track], getAudioTracks: () => [track] }) } }));
  return { track, played, microphone };
}

describe("assistant states", () => {
  it.each([
    ["off", "Yordamchi-X oʻchiq"],
    ["paused", "Yordamchi-X eksperiment vaqtida toʻxtatilgan (503)"],
    ["not_ready", "Yordamchi-X sozlanmagan (503)"],
  ])("%s: says why, takes no question, keeps the EKSPERIMENTAL label", async (state, title) => {
    const { calls, show } = setup("operator", { ...base, "GET /assistant-status": status({ state, enabled: state !== "off" }) });
    show(<Assistant />);
    await screen.findByText(title);
    expect(input()).toHaveProperty("disabled", true);
    expect(screen.getAllByText("EKSPERIMENTAL").length).toBeGreaterThan(0);
    expect(calls.some((c) => c.path.startsWith("/assistant/"))).toBe(false);
  });

  it("429 from /ask is shown with the server's reason", async () => {
    const { show } = setup("operator", { ...base, "POST /assistant/ask": () => Response.json({ detail: "you already have a question in progress" }, { status: 429 }) });
    show(<Assistant />);
    await screen.findByText("Hali suhbat yoʻq.");
    fireEvent.change(input(), { target: { value: "salom" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    await screen.findByText("Navbat yoki limit (429)");
    expect(screen.getByRole("alert").textContent).toContain("you already have a question in progress");
  });

  it("a stream that ends without `done` is reported as disconnected", async () => {
    const { show } = setup("operator", { ...base, "POST /assistant/ask": sse([["status", { state: "started", label: "x" }], ["token", { text: "Yarim" }]]) });
    show(<Assistant />);
    await screen.findByText("Hali suhbat yoʻq.");
    fireEvent.change(input(), { target: { value: "salom" } });
    fireEvent.click(screen.getByRole("button", { name: "Soʻrash" }));
    await screen.findByText(/Ulanish uzildi/);
  });

  it("citation opens its data block; accepting a proposal reports the existing action", async () => {
    const { calls, show } = setup("operator", {
      ...base, "GET /assistant/sessions/s1": session(),
      "POST /assistant/proposals/p1/accept": { status: "accepted", outcome: "already_exists", action_id: "a9", action_status: "pending_approval", risk_level: "L3", note: null },
      "GET /actions/a9": { id: "a9", incident_id: "inc-7", status: "pending_approval", risk_level: "L3", plan: [] },
    });
    show(<Assistant />, "/assistant?s=s1");
    const cite = await screen.findByRole("button", { name: "d1 · list_alerts" });
    expect(screen.queryByRole("table")).toBeNull();
    fireEvent.click(cite);
    expect(screen.getByRole("columnheader", { name: "qiymat" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "92.1%" })).toBeTruthy();
    expect(screen.queryByText(/a91f\|cpu_high/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Xom maʼlumot" }));
    expect(screen.getByText(/a91f\|cpu_high/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Qabul qilish" }));
    await screen.findByText(/Bu alert uchun amal allaqachon mavjud\. Amal holati: Tasdiq kutilmoqda/);
    await waitFor(() => expect(screen.getByRole("link", { name: "Insidentga oʻtish →" }).getAttribute("href")).toBe("/incidents/inc-7"));
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/assistant/proposals/p1/accept"]);
  });

  it("viewer sees the proposal but no button to act on it", async () => {
    const { show } = setup("viewer", { ...base, "GET /assistant/sessions/s1": session() });
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("Taklifni operator yoki administrator koʻrib chiqadi.");
    expect(screen.queryByRole("button", { name: "Qabul qilish" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Rad etish" })).toBeNull();
  });

  it("'Notoʻgʻri' opens a correction field and sends it", async () => {
    const { calls, show } = setup("viewer", { ...base, "GET /assistant/sessions/s1": session(), "POST /assistant/feedback": { id: "f1", rating: "down" } });
    show(<Assistant />, "/assistant?s=s1");
    fireEvent.click(await screen.findByRole("button", { name: "Notoʻgʻri" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Toʻgʻrisi qanday/ }), { target: { value: "aslida 57 %" } });
    fireEvent.click(screen.getByRole("button", { name: "Yuborish" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/assistant/feedback")?.body).toEqual({ message_id: "m1", rating: "down", correction: "aslida 57 %" }));
  });

  it.each([
    ["created", /bilim qoralamasi boʻldi/],
    ["too_long", /800 belgidan uzun/],
    ["limit", /juda koʻp/],
  ])("tells what became of the correction (%s) and that a draft is not used until approved", async (knowledge, note) => {
    const { show } = setup("viewer", { ...base, "GET /assistant/sessions/s1": session(), "POST /assistant/feedback": { id: "f1", rating: "down", knowledge } });
    show(<Assistant />, "/assistant?s=s1");
    fireEvent.click(await screen.findByRole("button", { name: "Notoʻgʻri" }));
    expect(screen.getByText(/admin tasdiqlamaguncha/)).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: /Toʻgʻrisi qanday/ }), { target: { value: "aslida 57 %" } });
    fireEvent.click(screen.getByRole("button", { name: "Yuborish" }));
    expect(await screen.findByText(note)).toBeTruthy();
  });
});

describe("flags of the knowledge feature", () => {
  const flagged = (flags: object[]) => ({ ...session(), messages: session().messages.map((m) => (m.id === "m1" ? { ...m, flags } : m)) });
  it("says which note an answer rests on, and that an abusive question got no model call", async () => {
    const { show } = setup("viewer", { ...base, "GET /assistant/sessions/s1": flagged([{ flag: "knowledge_used", blocks: ["k2"] }, { flag: "abusive" }]) });
    show(<Assistant />, "/assistant?s=s1");
    expect(await screen.findByText(/tasdiqlagan bilimga asoslangan \(k2\)/)).toBeTruthy();
    expect(screen.getByText(/qoʻpol soʻz bor: model chaqirilmadi/)).toBeTruthy();
  });
});

describe("speech", () => {
  const mic = () => screen.queryByRole("button", { name: "Ovoz bilan yozish" });
  const listen = () => screen.queryByRole("button", { name: "Eshittirish" });

  it("is offered only while the speech service is up, and names the author of the voice", async () => {
    const off = setup("viewer", { ...base, "GET /assistant/sessions/s1": session() });
    off.show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    expect([mic(), listen(), screen.queryByText(/Gapiring Nano/)]).toEqual([null, null, null]);
    cleanup();
    const on = setup("viewer", { ...base, "GET /assistant-status": status({ voice: true }), "GET /assistant/sessions/s1": session() });
    on.show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    expect(mic()).toHaveProperty("disabled", true); // jsdom has no microphone
    expect(listen()).toHaveProperty("disabled", false);
    expect(screen.getByText(/Gapiring v2.*CC BY 4\.0/)).toBeTruthy();
  });

  it("asks for the stored answer by its id, sends no text, and says when the service is busy", async () => {
    browserAudio();
    const { calls, show } = setup("viewer", {
      ...base, "GET /assistant-status": status({ voice: true }), "GET /assistant/sessions/s1": session(),
      "POST /assistant/messages/m1/speech": () => Response.json({ detail: "busy" }, { status: 503 }),
    });
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    fireEvent.click(listen()!);
    await screen.findByText(/Ovoz xizmati band yoki ishlamayapti/);
    expect(calls.filter((c) => c.method === "POST")).toEqual([{ method: "POST", path: "/assistant/messages/m1/speech", body: {} }]);
    expect(listen()).toHaveProperty("disabled", false);
  });

  const withVoice: Routes = { ...base, "GET /assistant-status": status({ voice: true }), "GET /assistant/sessions/s1": session() };

  it("puts the recognised text into the question box and never sends it", async () => {
    const { track } = browserAudio();
    const { calls, show } = setup("viewer", { ...withVoice, "POST /assistant/transcribe": { text: "web-01 da alert bormi", audio_s: 1, took_s: 0.1 } });
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    fireEvent.change(input(), { target: { value: "Salom," } });
    fireEvent.click(mic()!);
    fireEvent.click(await screen.findByRole("button", { name: "Yozib olishni tugatish" }));
    await waitFor(() => expect(input()).toHaveProperty("value", "Salom, web-01 da alert bormi"));
    expect(track.stop).toHaveBeenCalledOnce();
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/assistant/transcribe"]);
    expect((calls.find((c) => c.path === "/assistant/transcribe")!.body as Blob).type).toBe("audio/wav");
  });

  it("closes the microphone and sends nothing when the page is left while recording", async () => {
    const { track } = browserAudio();
    const { calls, show } = setup("viewer", withVoice);
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    fireEvent.click(mic()!);
    await screen.findByRole("button", { name: "Yozib olishni tugatish" });
    cleanup();
    expect(track.stop).toHaveBeenCalledOnce();
    await new Promise((r) => setTimeout(r, 20));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("opening the microphone cancels an answer that is still being fetched", async () => {
    const { played } = browserAudio();
    let answer: (r: Response) => void = () => {};
    const { show } = setup("viewer", { ...withVoice, "POST /assistant/messages/m1/speech": (() => new Promise<Response>((r) => { answer = r; })) as unknown as () => Response });
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    fireEvent.click(listen()!);
    fireEvent.click(mic()!);
    await screen.findByRole("button", { name: "Yozib olishni tugatish" });
    answer(new Response(new ArrayBuffer(8)));
    await new Promise((r) => setTimeout(r, 20));
    expect(played).toHaveLength(0);
    expect(listen()).toHaveProperty("disabled", false);
  });

  it("reads one answer at a time and stops on request", async () => {
    const { played } = browserAudio();
    const { show } = setup("viewer", { ...withVoice, "POST /assistant/messages/m1/speech": () => new Response(new ArrayBuffer(8)) });
    show(<Assistant />, "/assistant?s=s1");
    await screen.findByText("CPU 92 %.");
    fireEvent.click(listen()!);
    fireEvent.click(await screen.findByRole("button", { name: "Toʻxtatish" }));
    expect(played[0]!.stopped).toBe(true);
    await waitFor(() => expect(listen()).toBeTruthy());
  });
});

describe("conversation", () => {
  const done = { message_id: "m1", session_id: "s1", status: "ok", answer: "CPU 92 %.", citations: [], flags: [], blocks: {}, steps: [], metrics: {}, insufficient_data: false, hypotheses: null, missing_data: null, proposals: [] };
  const sound = () => new Response(new ArrayBuffer(8));
  const phrases = Object.fromEntries(["hello", "listening", "checking", "unclear", "failed", "bye"].map((k) => [`POST /assistant/phrases/${k}/speech`, sound]));
  /** Answers of /listen, one per clip. */
  const heard = (...events: object[]): Routes => ({ "POST /assistant/listen": () => Response.json(events.shift() ?? { event: "nothing", text: "" }) });
  const posts = (calls: { method: string; path: string }[]) => calls.filter((c) => c.method === "POST").map((c) => c.path.replace("/assistant/", ""));
  const until = (text: RegExp) => screen.findByText(text, undefined, { timeout: 4000 });
  const waiting = /deb chaqiring/;
  const open = async (extra: Routes, autoEnd = true) => {
    const audio = browserAudio(autoEnd);
    const page = setup("viewer", { ...base, "GET /assistant-status": status({ voice: true }), "GET /assistant/sessions/s1": session(), "POST /assistant/messages/m1/speech": sound, ...phrases, ...extra });
    page.show(<Assistant />, "/assistant");
    await screen.findByText("Hali suhbat yoʻq.");
    fireEvent.click(screen.getByRole("button", { name: "Yordamchi-X bilan gaplashish" }));
    return { ...audio, ...page };
  };
  const speak = (audio: { microphone: { say: (level: number, seconds: number) => void } }) => { audio.microphone.say(0, 0.5); audio.microphone.say(0.1, 1); audio.microphone.say(0, 1); };

  it("name, question, answer aloud, then a second question without the name", async () => {
    const t = await open({ ...heard({ event: "nothing", text: "" }, { event: "question", text: "Serverlar holati qanday?" }, { event: "stop", text: "" }), "POST /assistant/ask": sse([["done", done]]) });
    await until(waiting);
    speak(t); // said to somebody else
    await until(waiting);
    speak(t);
    await screen.findByText(/Siz: Serverlar holati qanday\?/);
    await until(/Eshitaman, gapiring/);
    speak(t);
    await until(waiting);
    expect(posts(t.calls)).toEqual(["phrases/hello/speech", "listen?named=true", "listen?named=true", "ask", "messages/m1/speech", "listen?named=false", "phrases/bye/speech"]);
    expect(t.calls.find((c) => c.path === "/assistant/ask")!.body).toEqual({ question: "Serverlar holati qanday?" });
    expect((t.calls.find((c) => c.path.startsWith("/assistant/listen"))!.body as Blob).type).toBe("audio/wav");
  });

  it("a question can be dropped before it is sent", async () => {
    const t = await open(heard({ event: "question", text: "Notoʻgʻri eshitilgan savol" }));
    await until(waiting);
    speak(t);
    fireEvent.click(await screen.findByRole("button", { name: "Bekor qilish" }));
    await until(waiting); // the name is needed again
    expect(posts(t.calls)).not.toContain("ask");
  });

  it("a failed question is said aloud and the talk goes on", async () => {
    const t = await open({ ...heard({ event: "question", text: "salom" }), "POST /assistant/ask": () => Response.json({ detail: "limit" }, { status: 429 }) });
    await until(waiting);
    speak(t);
    await until(/Eshitaman, gapiring/);
    expect(posts(t.calls)).toContain("phrases/failed/speech");
  });

  it("noise after an answer does not keep the window without a name open", async () => {
    const clock = vi.spyOn(performance, "now").mockReturnValue(0);
    const t = await open({ ...heard({ event: "called", text: "" }) });
    await until(waiting);
    speak(t);
    await until(/Eshitaman, gapiring/);
    clock.mockReturnValue(7000);
    speak(t);
    await waitFor(() => expect(posts(t.calls).at(-1)).toBe("listen?named=false"));
    await until(/Eshitaman, gapiring/);
    clock.mockReturnValue(9000);
    speak(t); // began inside the window
    await until(waiting);
    speak(t);
    await waitFor(() => expect(posts(t.calls).at(-1)).toBe("listen?named=true"));
    clock.mockRestore();
  });

  it("waits and goes on when the service is busy", async () => {
    let busy = true;
    const t = await open({ "POST /assistant/listen": () => { const was = busy; busy = false; return was ? Response.json({ detail: "busy" }, { status: 503, headers: { "Retry-After": "1" } }) : Response.json({ event: "stop", text: "" }); } });
    await until(waiting);
    speak(t);
    await until(/Tushunib olyapman/);
    await until(waiting);
    speak(t);
    await waitFor(() => expect(posts(t.calls).at(-1)).toBe("phrases/bye/speech"));
  });

  it("alone uses the microphone and the speaker, and says nothing after it was ended", async () => {
    let answer: (r: Response) => void = () => {};
    const t = await open({ ...heard({ event: "question", text: "Nega CPU oshdi?" }), "POST /assistant/ask": (() => new Promise<Response>((r) => { answer = r; })) as unknown as () => Response });
    await until(waiting);
    expect(screen.getByRole("button", { name: "Ovoz bilan yozish" })).toHaveProperty("disabled", true);
    speak(t);
    await until(/Tekshiryapman/);
    fireEvent.click(screen.getByRole("button", { name: "Suhbatni tugatish" }));
    expect(screen.getByRole("button", { name: "Ovoz bilan yozish" })).toHaveProperty("disabled", false);
    await new Promise((r) => setTimeout(r, 2700));
    answer(sse([["done", done]])());
    await screen.findByRole("button", { name: "Eshittirish" });
    expect(posts(t.calls)).toEqual(["phrases/hello/speech", "listen?named=true", "ask"]);
  });

  it("says that the microphone is gone when it is unplugged, also while the assistant speaks", async () => {
    const t = await open({}, false);
    await screen.findByRole("button", { name: "Jim" });
    t.track.onended?.();
    fireEvent.click(screen.getByRole("button", { name: "Jim" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Mikrofon topilmadi.");
  });

  it("closes the microphone when it is switched off, when the page is left and when the service stops", async () => {
    let t = await open({});
    await until(waiting);
    fireEvent.click(screen.getByRole("button", { name: "Suhbatni tugatish" }));
    expect(t.track.stop).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Yordamchi-X bilan gaplashish" })).toBeTruthy();
    cleanup();
    t = await open({});
    await until(waiting);
    cleanup();
    expect(t.track.stop).toHaveBeenCalled();
    t = await open({ "POST /assistant/listen": () => Response.json({ detail: "paused" }, { status: 503 }) });
    await until(waiting);
    speak(t);
    await screen.findByRole("alert");
    expect(t.track.stop).toHaveBeenCalled();
  });

  it("is quiet at once when asked", async () => {
    const t = await open({}, false); // the greeting never ends by itself
    fireEvent.click(await screen.findByRole("button", { name: "Jim" }));
    await until(waiting);
    expect(t.played[0]!.stopped).toBe(true);
  });
});

describe("review regressions", () => {
  const done = { message_id: "m1", session_id: "s1", status: "ok", answer: "CPU 92 %.", citations: [], flags: [], blocks: {}, steps: [], metrics: {}, insufficient_data: false, hypotheses: null, missing_data: null, proposals: [] };

  it("a finished turn does not take over a later prefilled question", async () => {
    const { show } = setup("operator", { ...base, "GET /assistant/sessions/s1": session(), "POST /assistant/ask": sse([["done", done]]) });
    show(<><Link to="/assistant?q=Yangi%20savol">prefill</Link><Assistant /></>, "/assistant");
    await screen.findByText("Hali suhbat yoʻq.");
    fireEvent.change(input(), { target: { value: "Nega CPU oshdi?" } });
    fireEvent.click(screen.getByRole("button", { name: "Soʻrash" }));
    await screen.findByRole("button", { name: "d1 · list_alerts" }); // moved to the stored session
    fireEvent.click(screen.getByRole("link", { name: "prefill" }));
    await waitFor(() => expect(input()).toHaveProperty("value", "Yangi savol"));
    await new Promise((r) => setTimeout(r, 50));
    expect(input()).toHaveProperty("value", "Yangi savol");
    expect(screen.queryByRole("button", { name: "d1 · list_alerts" })).toBeNull();
  });

  it("the overview card never puts a new question above the previous answer", async () => {
    const s1 = session();
    s1.messages.push({ ...s1.messages[0]!, id: "q2", content: "Keyingi savol" });
    const { show } = setup("operator", { ...base, "GET /assistant/sessions": [{ id: "s1", title: "x", questions: 2, last_activity_at: "2026-12-08T06:15:00Z" }], "GET /assistant/sessions/s1": s1 });
    show(<SummaryCard />);
    await screen.findByText("CPU 92 %.");
    expect(screen.getByText(/Nega CPU oshdi\?/)).toBeTruthy();
    expect(screen.queryByText(/Keyingi savol/)).toBeNull();
  });
});

describe("telegram linking", () => {
  const status = { name: "Jarvis", enabled: false, state: "off", model_up: false, busy: false };

  it("shows a one-time code as the exact bot message, also while the assistant is off", async () => {
    const { calls, show } = setup("viewer", {
      "GET /assistant-status": status,
      "GET /telegram-link": unlinked,
      "POST /telegram-link/code": { code: "ABCDE23456", expires_at: new Date(Date.now() + 600_000).toISOString() },
    });
    show(<Assistant />, "/assistant");
    expect(screen.queryByText(/ABCDE23456/)).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Telegramʼni bogʻlash" }));
    expect(await screen.findByText("/link ABCDE23456")).toBeTruthy();
    expect(calls.filter((c) => c.method === "POST" && c.path === "/telegram-link/code")).toHaveLength(1);
  });

  it("a linked account can be revoked", async () => {
    const { calls, show } = setup("operator", {
      "GET /assistant-status": status,
      "GET /telegram-link": { ...unlinked, linked: true, telegram_username: "ali", linked_at: "2026-12-08T07:00:00Z" },
      "DELETE /telegram-link": { linked: false, revoked: true },
    });
    show(<Assistant />, "/assistant");
    expect(await screen.findByText(/@ali/)).toBeTruthy();
    expect(screen.getByText(/\/jarvis savolingiz/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Bogʻlanishni bekor qilish" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/telegram-link")).toBe(true));
  });

  it("offers no button, and says why, when Telegram is not set up", async () => {
    const { calls, show } = setup("viewer", {
      "GET /assistant-status": status,
      "GET /telegram-link": { ...unlinked, available: false, reason: "not_configured" },
    });
    show(<Assistant />, "/assistant");
    expect(await screen.findByText(/TELEGRAM_BOT_TOKEN/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Telegramʼni bogʻlash" })).toBeNull();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });
});

describe("deleting a conversation", () => {
  const sessions = [{ id: "s1", channel: "api", created_at: "", last_activity_at: "2026-12-08T06:15:00Z", title: "Nega CPU oshdi?", questions: 1 }];
  const routes = (): Routes => ({ ...base, "GET /assistant/sessions": sessions, "DELETE /assistant/sessions/s1": () => new Response(null, { status: 204 }) });

  it("asks first, and deletes only after the confirmation", async () => {
    const { calls, show } = setup("viewer", routes());
    show(<Assistant />, "/assistant?s=s1");
    fireEvent.click(await screen.findByRole("button", { name: "Oʻchirish: Nega CPU oshdi?" }));
    expect(await screen.findByText(/Suhbat oʻchirilsinmi/)).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Bekor qilish" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Oʻchirish: Nega CPU oshdi?" }));
    const dialog = await screen.findByRole("dialog", { hidden: true });
    fireEvent.click(within(dialog).getByRole("button", { name: "Oʻchirish", hidden: true }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/assistant/sessions/s1")).toBe(true));
  });

  it("says so when a question is still running", async () => {
    const { show } = setup("viewer", { ...routes(), "DELETE /assistant/sessions/s1": () => Response.json({ detail: "a question is in progress" }, { status: 409 }) });
    show(<Assistant />, "/assistant");
    fireEvent.click(await screen.findByRole("button", { name: "Oʻchirish: Nega CPU oshdi?" }));
    const dialog = await screen.findByRole("dialog", { hidden: true });
    fireEvent.click(within(dialog).getByRole("button", { name: "Oʻchirish", hidden: true }));
    expect(await screen.findByText(/hali javob bermoqda/)).toBeTruthy();
  });
});
