import { describe, expect, it } from "vitest";
import { Segmenter } from "./ear";

const SIZE = 320;
const frame = (level: number): Float32Array => Float32Array.from({ length: SIZE }, (_, i) => (i % 2 ? level : -level));
/** Feeds [level, seconds] pieces; returns the length of every clip in seconds. */
function clips(...pieces: [number, number][]): number[] {
  const cut = new Segmenter();
  const out: number[] = [];
  for (const [level, seconds] of pieces)
    for (let i = 0; i < seconds * 50; i++) {
      const clip = cut.push(frame(level));
      if (clip) out.push(clip.length / SIZE / 50);
    }
  return out;
}

describe("Segmenter", () => {
  it("cuts one clip per utterance, with a little sound from before the first word", () => {
    const [first, second, ...more] = clips([0.001, 2], [0.1, 1], [0.001, 2], [0.05, 2], [0.001, 2]);
    expect(more).toEqual([]);
    expect(first).toBeCloseTo(1 + 0.2 + 0.8, 1);
    expect(second).toBeCloseTo(2 + 0.2 + 0.8, 1);
  });
  it("does not cut at the pause between the name and the question", () =>
    expect(clips([0.001, 1], [0.1, 0.5], [0.001, 0.5], [0.1, 1], [0.001, 1])).toHaveLength(1));
  it("hears nothing in silence, a click or a steady noise", () => {
    expect(clips([0, 5])).toEqual([]);
    expect(clips([0.001, 1], [0.5, 0.08], [0.001, 2])).toEqual([]);
    expect(clips([0.02, 30])).toEqual([]);
  });
  it("hears speech over the noise of a server room", () => expect(clips([0.02, 4], [0.15, 1], [0.02, 2])).toHaveLength(1));
  it("gets used to a noise that starts suddenly", () => expect(clips([0.001, 4], [0.05, 60]).length).toBeLessThanOrEqual(1));
  it("knows the room before the first word: the noise is measured between two clips too", () => {
    const cut = new Segmenter();
    for (let i = 0; i < 50; i++) cut.measure(frame(0.001));
    let clip: Float32Array | null = null;
    for (let i = 0; i < 100; i++) clip ??= cut.push(frame(i < 50 ? 0.1 : 0.001));
    expect(clip).not.toBeNull();
  });
  it("never makes a clip that the service refuses", () => {
    const talk = Array.from({ length: 40 }, (): [number, number][] => [[0.1, 0.8], [0.001, 0.2]]).flat();
    const all = clips(...talk);
    expect(all.length).toBeGreaterThan(1);
    expect(Math.max(...all)).toBeLessThanOrEqual(15);
  });
});
