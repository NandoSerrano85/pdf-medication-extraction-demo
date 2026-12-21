import { describe, expect, it } from "vitest";
import { packetLink, parseRoute, routeHash } from "./route";

describe("addresses", () => {
  it("gives every screen an address and reads it back", () => {
    for (const route of [
      { view: "home" as const },
      { view: "find" as const },
      { view: "profile" as const },
      { view: "packet" as const, caseId: "packet-0a1b2c3d4e5f" },
    ]) {
      expect(parseRoute(routeHash(route))).toEqual(route);
    }
  });

  it("opens Home for an empty or unknown address", () => {
    expect(parseRoute("")).toEqual({ view: "home" });
    expect(parseRoute("#/nowhere")).toEqual({ view: "home" });
    expect(parseRoute("#/packet/")).toEqual({ view: "home" });
  });

  it("refuses a packet address that holds anything but a packet number", () => {
    expect(parseRoute("#/packet/a/b")).toEqual({ view: "home" });
    expect(parseRoute("#/packet/a%20b")).toEqual({ view: "home" });
    expect(parseRoute("#/packet/a?name=Dana")).toEqual({ view: "home" });
  });

  it("builds a link that holds only the packet number", () => {
    expect(packetLink("https://example.test", "/", "packet-0a1b2c3d4e5f")).toBe(
      "https://example.test/#/packet/packet-0a1b2c3d4e5f",
    );
  });
});
