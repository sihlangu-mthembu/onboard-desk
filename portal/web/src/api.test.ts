import { describe, expect, it } from "vitest";
import { parseEvents } from "./api";

describe("server-sent events", () => {
  it("joins the streamed pieces and ignores the end marker", () => {
    const raw = 'data: {"delta":"Your"}\n\ndata: {"delta":" application"}\n\ndata: [DONE]\n\n';
    expect(parseEvents(raw).join("")).toBe("Your application");
  });
});
