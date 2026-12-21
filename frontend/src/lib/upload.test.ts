import { describe, expect, it } from "vitest";
import type { UploadStatus } from "../api";
import {
  anyReading,
  failedNotShown,
  finished,
  nextDelay,
  readingCount,
  readingLine,
  readingTitle,
  uploadLine,
} from "./upload";

const upload = (
  case_id: string,
  status: UploadStatus["status"],
  detail: string | null = null,
): UploadStatus => ({ case_id, file: `${case_id}.pdf`, status, detail });

describe("files that are read after the upload", () => {
  it("asks quickly at first and then every three seconds", () => {
    expect([0, 1, 2, 3, 9].map(nextDelay)).toEqual([500, 1000, 2000, 3000, 3000]);
  });

  it("keeps asking only while a file is being read", () => {
    expect(anyReading([upload("a", "failed"), upload("b", "reading")])).toBe(true);
    expect(anyReading([upload("a", "failed")])).toBe(false);
    expect(anyReading([])).toBe(false);
  });

  it("knows a file is read when it has left the waiting list", () => {
    const before = [upload("a", "reading"), upload("b", "reading"), upload("c", "failed")];
    const now = [upload("b", "reading")];
    expect(finished(before, now)).toEqual(["a"]);
  });

  it("does not take a failed read for a finished one", () => {
    const before = [upload("a", "reading")];
    expect(finished(before, [upload("a", "failed", "not a PDF")])).toEqual([]);
  });

  it("says the person can keep working, gives the reason on failure, and says when it stopped asking", () => {
    expect(uploadLine(upload("a", "reading"))).toContain("You can keep working");
    expect(uploadLine(upload("a", "failed", "This file could not be read: not a PDF"))).toContain("not a PDF");
    expect(uploadLine(upload("a", "reading"), true)).toContain("Still being read");
    expect(uploadLine(upload("a", "failed", "why"), true)).toBe("why");
  });

  it("stands for every file being read with one heading", () => {
    expect(readingTitle(1)).toBe("Reading 1 file");
    expect(readingTitle(2950)).toBe("Reading 2,950 files");
    expect(readingLine(1)).toBe("You can keep working. It joins the list when it is ready.");
    expect(readingLine(48)).toContain("Each file joins the list");
    expect(readingLine(48, true)).toContain("Still being read");
  });

  it("counts files being read beyond the rows sent", () => {
    const rows = [upload("a", "failed"), upload("b", "reading"), upload("c", "reading")];
    expect(readingCount(rows, 120)).toBe(120);
    expect(readingCount(rows)).toBe(2);
    expect(readingCount([], 0)).toBe(0);
  });

  it("counts failed files beyond the rows sent", () => {
    const rows = [upload("a", "failed"), upload("b", "reading")];
    // 30 rows not sent, 20 of them still being read: 10 failed ones are not shown.
    expect(failedNotShown(rows, 30, 21)).toBe(10);
    expect(failedNotShown(rows, 119, 120)).toBe(0);
    expect(failedNotShown(rows, 0, 1)).toBe(0);
  });
});
