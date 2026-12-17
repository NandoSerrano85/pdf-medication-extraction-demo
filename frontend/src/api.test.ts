import { afterEach, describe, expect, it, vi } from "vitest";
import { locate } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("locate", () => {
  it("sends the source text in the body, never in the URL", async () => {
    const rects = [{ x: 0.1, y: 0.2, w: 0.3, h: 0.04 }];
    const fetchMock = vi.fn(
      async (_url: string, _init?: RequestInit) =>
        new Response(JSON.stringify({ page: 2, rects }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const found = await locate("case-a", 2, "Warfarin 5 mg nightly");

    expect(found).toEqual(rects);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    // Server and proxy logs keep the URL, so nothing from the document may be in it.
    expect(url).toBe("/api/cases/case-a/locate");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ page: 2, text: "Warfarin 5 mg nightly" });
  });
});
