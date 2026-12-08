// Incremental parser for the text/event-stream body of POST /assistant/ask (EventSource cannot
// POST). Feed decoded chunks in any split; it returns the complete events seen so far.

export interface SseEvent { event: string; data: string; id: string | null }

export function createSseParser(): (chunk: string) => SseEvent[] {
  let buffer = "";
  return (chunk) => {
    buffer += chunk;
    // a trailing "\r" may be half of "\r\n": keep it for the next chunk
    const cut = buffer.endsWith("\r") ? buffer.length - 1 : buffer.length;
    const blocks = buffer.slice(0, cut).split(/\r\n\r\n|\n\n|\r\r/);
    buffer = (blocks.pop() ?? "") + buffer.slice(cut);
    return blocks.flatMap((block) => {
      let event = "message";
      let id: string | null = null;
      const data: string[] = [];
      for (const line of block.split(/\r\n|\n|\r/)) {
        if (!line || line.startsWith(":")) continue;
        const colon = line.indexOf(":");
        const field = colon < 0 ? line : line.slice(0, colon);
        const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
        if (field === "event") event = value;
        else if (field === "data") data.push(value);
        else if (field === "id") id = value;
      }
      return data.length ? [{ event, id, data: data.join("\n") }] : [];
    });
  };
}
