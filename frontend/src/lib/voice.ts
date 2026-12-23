// Browser side of the assistant's speech (ADR 0012). Everything stays between this page and our own
// backend: the clip is sent once, as a WAV, and is kept nowhere.

export const RATE = 16_000;
export const MAX_CLIP_S = 29; // the service refuses clips over 30 s

/** 16-bit mono PCM in a WAV container: the only format the speech service reads. */
export function toWav(samples: Float32Array, rate = RATE): Blob {
  const out = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const word = (at: number, text: string): void => { for (let i = 0; i < 4; i++) out.setUint8(at + i, text.charCodeAt(i)); };
  word(0, "RIFF"); out.setUint32(4, 36 + samples.length * 2, true); word(8, "WAVE");
  word(12, "fmt "); out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
  out.setUint32(24, rate, true); out.setUint32(28, rate * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true);
  word(36, "data"); out.setUint32(40, samples.length * 2, true);
  samples.forEach((x, i) => out.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, x)) * 32767), true));
  return new Blob([out.buffer as ArrayBuffer], { type: "audio/wav" });
}

/** What the browser recorded (webm, ogg or mp4) as a WAV of at most 30 s. */
export async function clipToWav(clip: Blob): Promise<Blob> {
  // decodeAudioData resamples to the rate of its context
  const audio = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await clip.arrayBuffer());
  const mono = new Float32Array(Math.min(audio.length, RATE * 30));
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const from = audio.getChannelData(c);
    for (let i = 0; i < mono.length; i++) mono[i]! += from[i]! / audio.numberOfChannels;
  }
  return toWav(mono);
}

export const canRecord = (): boolean => typeof MediaRecorder !== "undefined" && navigator.mediaDevices !== undefined;

let finish: (() => void) | null = null; // the recording that is open

export interface Recording { stop: () => void; cancel: () => void; clip: Promise<Blob | null> }

/** Opens the microphone (the browser asks the user the first time) and records until `stop`. */
export async function record(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const release = (): void => stream.getTracks().forEach((t) => t.stop()); // the browser's "microphone in use" sign goes off
  let recorder: MediaRecorder;
  try {
    recorder = new MediaRecorder(stream, { audioBitsPerSecond: 128_000 });
    recorder.start();
  } catch (e) {
    release();
    throw e;
  }
  const parts: Blob[] = [];
  let keep = true;
  const clip = new Promise<Blob | null>((resolve) => {
    recorder.ondataavailable = (e) => { parts.push(e.data); };
    recorder.onstop = () => {
      clearTimeout(limit);
      finish = null;
      release();
      resolve(keep ? new Blob(parts, { type: recorder.mimeType }) : null);
    };
  });
  const stop = (): void => { if (recorder.state !== "inactive") recorder.stop(); };
  const limit = setTimeout(stop, MAX_CLIP_S * 1000);
  finish = stop;
  return { stop, cancel: () => { keep = false; stop(); }, clip };
}

/** Recognised text goes after what is already typed. */
export const appendText = (typed: string, heard: string, max = 1000): string =>
  [typed.trimEnd(), heard.trim()].filter(Boolean).join(" ").slice(0, max);

let silence: (() => void) | null = null;

/** Stops the answer that is being read aloud or still being fetched, if any. */
export const hush = (): void => silence?.();

export const SPEECH_RATE = 24_000;

/** Bytes of 16-bit samples -> numbers; a sample cut in two by the network waits in `rest`. */
export function fromPcm(rest: Uint8Array, bytes: Uint8Array): { samples: Float32Array<ArrayBuffer>; rest: Uint8Array } {
  const all = new Uint8Array(rest.length + bytes.length);
  all.set(rest);
  all.set(bytes, rest.length);
  const view = new DataView(all.buffer);
  const samples = new Float32Array(all.length >> 1);
  for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
  return { samples, rest: all.slice(samples.length * 2) };
}

let speaker: AudioContext | null = null;
/** One output for the whole page, opened in a click: a browser may keep a later one silent. */
export function unlock(): AudioContext {
  speaker ??= new AudioContext({ sampleRate: SPEECH_RATE });
  void speaker.resume();
  return speaker;
}

/** Plays raw samples while they are still being made, one answer at a time on the page; `onEnd`
 *  runs once, at the end or when something else stops it (then the server stops too). Called
 *  after a click: browsers allow no sound otherwise. */
export async function play(load: (signal: AbortSignal) => Promise<Response>, onStart: () => void, onEnd: () => void): Promise<void> {
  hush();
  finish?.(); // the microphone must not hear the answer
  const context = unlock();
  const sources: AudioBufferSourceNode[] = [];
  const request = new AbortController();
  let ended = false;
  const end = (): void => {
    if (ended) return;
    ended = true;
    if (silence === end) silence = null;
    request.abort();
    sources.forEach((x) => x.stop());
    void context.suspend();
    onEnd();
  };
  silence = end;
  try {
    const { body } = await load(request.signal);
    if (!body) throw new Error("no response body");
    const reader = body.getReader();
    let rest: Uint8Array = new Uint8Array(0);
    let next = 0; // the frame where the next piece starts: whole frames, so that pieces join without a click
    for (;;) {
      const { done, value } = await reader.read();
      if (ended) return;
      if (done) break;
      const got = fromPcm(rest, value);
      rest = got.rest;
      if (!got.samples.length) continue;
      const buffer = context.createBuffer(1, got.samples.length, SPEECH_RATE);
      buffer.copyToChannel(got.samples, 0);
      const now = Math.ceil(context.currentTime * SPEECH_RATE);
      if (next < now) next = now + 0.2 * SPEECH_RATE; // the start, or the model fell behind
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      source.start(next / SPEECH_RATE);
      next += buffer.length;
      sources.push(source);
      if (sources.length === 1) onStart();
    }
    const last = sources.at(-1);
    if (!last || context.currentTime * SPEECH_RATE >= next) end();
    else last.onended = end;
  } catch (e) {
    if (ended) return; // stopped meanwhile: the user no longer waits for it
    end();
    throw e;
  }
}
