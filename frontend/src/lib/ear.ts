// The open microphone of a conversation (ADR 0012): it cuts what it hears into clips of speech.
// Silence never leaves the page; a clip goes to our own backend once and is kept nowhere.
import { RATE, toWav } from "./voice";

const PER_SECOND = 50; // frames of 20 ms, see public/capture-worklet.js
const WINDOW = 3 * PER_SECOND; // the quietest moment of the last 3 s is the noise of the room
const BEFORE = 0.3 * PER_SECOND; // kept from before the first loud frame: a word starts softly
const PAUSE = 0.8 * PER_SECOND; // this much quiet ends a clip
const LONGEST = 15 * PER_SECOND;
const SHORTEST = 0.24 * PER_SECOND; // of loud frames: less is a click or a cough
const QUIET = 0.006; // about -44 dBFS: below this nobody speaks

export const loudness = (frame: Float32Array): number => Math.sqrt(frame.reduce((sum, x) => sum + x * x, 0) / frame.length);

/** Frames in, a clip out when somebody has finished speaking. */
export class Segmenter {
  private levels: number[] = [];
  private frames: Float32Array[] = [];
  private open = false;
  private loud = 0;
  private quiet = 0;

  /** Learns the noise of the room; nothing of the frame is kept. */
  measure(frame: Float32Array): number {
    const level = loudness(frame);
    this.levels.push(level);
    if (this.levels.length > WINDOW) this.levels.shift();
    return level;
  }

  push(frame: Float32Array): Float32Array | null {
    const level = this.measure(frame);
    const isLoud = level > Math.max(QUIET, 3 * Math.min(...this.levels));
    this.frames.push(frame);
    if (!this.open) {
      this.loud = isLoud ? this.loud + 1 : Math.max(0, this.loud - 1);
      if (this.loud < 5) {
        if (this.frames.length > BEFORE) this.frames.shift();
        return null;
      }
      this.open = true;
      this.quiet = 0;
      return null;
    }
    if (isLoud) { this.loud++; this.quiet = 0; } else this.quiet++;
    if (this.quiet < PAUSE && this.frames.length < LONGEST) return null;
    const { frames, loud } = this;
    this.forget();
    if (loud < SHORTEST) return null;
    const clip = new Float32Array(frames.length * frame.length);
    frames.forEach((f, i) => clip.set(f, i * frame.length));
    return clip;
  }

  forget(): void {
    this.frames = [];
    this.open = false;
    this.loud = 0;
  }

  /** Somebody is speaking now. */
  get speaking(): boolean { return this.open; }
}

export interface Ear {
  /** The next clip as a WAV; null when nobody starts to speak within `ms`. Between two calls the
   *  ear is closed: what is said while the assistant speaks or thinks is not recorded. */
  next: (ms?: number) => Promise<Blob | null>;
  close: () => void;
}

/** Opens the microphone (the browser asks the user the first time) until `close`. */
export async function openEar(onLevel: (level: number) => void): Promise<Ear> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  const cut = new Segmenter();
  let context: AudioContext | null = null;
  let hear: ((frame: Float32Array) => void) | null = null;
  let fail: ((e: unknown) => void) | null = null;
  let over: DOMException | null = null; // why nothing will be heard any more
  const finish = (why: DOMException): void => {
    if (over) return;
    over = why;
    stream.getTracks().forEach((t) => t.stop()); // the browser's "microphone in use" sign goes off
    void context?.close();
    fail?.(why);
  };
  const close = (): void => finish(new DOMException("closed", "AbortError"));
  stream.getAudioTracks()[0]!.onended = () => finish(new DOMException("unplugged", "NotFoundError"));
  try {
    context = new AudioContext({ sampleRate: RATE });
    await context.audioWorklet.addModule("/capture-worklet.js");
    const node = new AudioWorkletNode(context, "capture");
    node.port.onmessage = (e: MessageEvent<Float32Array>) => { if (hear) hear(e.data); else cut.measure(e.data); };
    context.createMediaStreamSource(stream).connect(node).connect(context.destination); // its output is silent
  } catch (e) {
    close();
    throw e;
  }
  return {
    close,
    next: (ms = Infinity) => new Promise((resolve, reject) => {
      cut.forget();
      const done = (settle: () => void): void => { hear = null; fail = null; onLevel(0); settle(); };
      if (over) { reject(over); return; }
      let heard = 0;
      fail = (e) => done(() => reject(e));
      hear = (frame) => {
        heard++;
        onLevel(loudness(frame));
        const clip = cut.push(frame);
        if (clip) done(() => resolve(toWav(clip)));
        else if (!cut.speaking && (heard * 1000) / PER_SECOND >= ms) done(() => resolve(null));
      };
    }),
  };
}
