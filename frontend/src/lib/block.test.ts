import { describe, expect, it } from "vitest";
import { parseBlock } from "./block";

const block = (header: object, ...rows: string[]) => ['<data id="d1">', JSON.stringify(header), ...rows, "</data>"].join("\n");

describe("data block", () => {
  it("rows become a table; shared values come back as columns, counts as fields", () => {
    const v = parseBlock(block(
      { tool: "list_alerts", hostname: "web-01", vaqt: "UTC", ustunlar: "id|qoida|qiymat|chegara", hammasida: { holat: "firing" }, guruhlar: { host: { "web-01": 2 } }, qatorlar: 5, korsatildi: 2 },
      "a1|mem_high|93%|90%", "a2|mem_drift|93%|12 ball", "5 ta qatordan 2 tasi ko'rsatildi",
    ));
    expect(v?.tables).toEqual([{ kind: "", columns: ["id", "qoida", "qiymat", "chegara", "holat"], rows: [["a1", "mem_high", "93%", "90%", "firing"], ["a2", "mem_drift", "93%", "12 ball", "firing"]] }]);
    expect(v?.fields).toEqual([["hostname", "web-01"], ["vaqt", "UTC"], ["guruhlar.host", "web-01: 2"], ["qatorlar", "5"], ["korsatildi", "2"]]);
    expect(v?.notes).toEqual(["5 ta qatordan 2 tasi ko'rsatildi"]);
  });

  it("splits row kinds and ignores the remark after the column list", () => {
    const v = parseBlock(block(
      { tool: "get_server_status", ustunlar: "S|host|holat; A|id|qoida|qiymat (yonib turgan alertlar); X|playbook" },
      "S|web-01|online", "A|a1|mem_high|93%", "A|a2|cpu_high|99%",
    ));
    expect(v?.tables.map((t) => [t.kind, t.columns.length, t.rows.length])).toEqual([["S", 2, 1], ["A", 3, 2]]);
  });

  it("no rows is a table-less view; anything else is left as raw text", () => {
    expect(parseBlock(block({ tool: "list_alerts", ustunlar: "", qatorlar: 0 }))?.tables).toEqual([]);
    expect(parseBlock("a91f|cpu_high")).toBeNull();
    expect(parseBlock('<data id="d1">\nnot json\n</data>')).toBeNull();
    expect(parseBlock(block({ tool: "x" }))).toBeNull();
  });
});
