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

export interface Recording { stop: () => void; cancel: () => void; clip: Promise<Blob | null> }

/** Opens the microphone (the browser asks the user the first time) and records until `stop`. */
export async function record(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 128_000 });
  const parts: Blob[] = [];
  let keep = true;
  const clip = new Promise<Blob | null>((resolve) => {
    recorder.ondataavailable = (e) => { parts.push(e.data); };
    recorder.onstop = () => {
      clearTimeout(limit);
      stream.getTracks().forEach((t) => t.stop()); // the browser's "microphone in use" sign goes off
      resolve(keep ? new Blob(parts, { type: recorder.mimeType }) : null);
    };
  });
  const stop = (): void => { if (recorder.state !== "inactive") recorder.stop(); };
  const limit = setTimeout(stop, MAX_CLIP_S * 1000);
  recorder.start();
  return { stop, cancel: () => { keep = false; stop(); }, clip };
}

/** Recognised text goes after what is already typed. */
export const appendText = (typed: string, heard: string, max = 1000): string =>
  [typed.trimEnd(), heard.trim()].filter(Boolean).join(" ").slice(0, max);

let silence: (() => void) | null = null;

/** Stops the answer that is being read aloud, if any. */
export const hush = (): void => silence?.();

/** Plays a WAV; `onEnd` runs once, at the end or when something else stops it. Web Audio, because
 *  the page's CSP allows no blob: media. */
export async function play(context: AudioContext, wav: ArrayBuffer, onEnd: () => void): Promise<void> {
  hush();
  const source = context.createBufferSource();
  source.buffer = await context.decodeAudioData(wav);
  source.connect(context.destination);
  let ended = false;
  const end = (): void => {
    if (ended) return;
    ended = true;
    if (silence === stop) silence = null;
    void context.close();
    onEnd();
  };
  const stop = (): void => { source.stop(); end(); };
  source.onended = end;
  silence = stop;
  source.start();
}
