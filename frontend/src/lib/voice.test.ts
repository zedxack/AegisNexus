import { describe, expect, it } from "vitest";
import { appendText, fromPcm, toWav } from "./voice";

describe("toWav", () => {
  it("writes the header the speech service checks (16 kHz, mono, 16-bit) and clips loud samples", async () => {
    const wav = toWav(new Float32Array([0, 0.5, -1, 3]));
    const v = new DataView(await wav.arrayBuffer());
    const word = (at: number): string => String.fromCharCode(...[0, 1, 2, 3].map((i) => v.getUint8(at + i)));
    expect([word(0), word(8), word(12), word(36)]).toEqual(["RIFF", "WAVE", "fmt ", "data"]);
    expect([v.getUint16(20, true), v.getUint16(22, true), v.getUint32(24, true), v.getUint16(34, true)]).toEqual([1, 1, 16_000, 16]);
    expect([v.getUint32(4, true), v.getUint32(40, true), v.byteLength]).toEqual([44, 8, 52]);
    expect([0, 1, 2, 3].map((i) => v.getInt16(44 + i * 2, true))).toEqual([0, 16384, -32767, 32767]);
    expect(wav.type).toBe("audio/wav");
  });
});

describe("appendText", () => {
  it.each([
    ["", "alertlar bormi", "alertlar bormi"],
    ["Kecha ", " nechta alert boʻldi ", "Kecha nechta alert boʻldi"],
    ["Kecha", "", "Kecha"],
  ])("%j + %j", (typed, heard, want) => expect(appendText(typed, heard)).toBe(want));
  it("keeps the length limit of a question", () => expect(appendText("a".repeat(990), "b".repeat(50))).toHaveLength(1000));
});

describe("fromPcm", () => {
  it("joins a sample that the network cut in two", () => {
    const bytes = new Uint8Array(new Int16Array([0, 16384, -32768, 8192]).buffer);
    let rest: Uint8Array = new Uint8Array(0);
    const out: number[] = [];
    for (const piece of [bytes.slice(0, 3), bytes.slice(3, 4), bytes.slice(4)]) {
      const got = fromPcm(rest, piece);
      rest = got.rest;
      out.push(...got.samples);
    }
    expect(out).toEqual([0, 0.5, -1, 0.25]);
    expect(rest).toHaveLength(0);
  });
});
