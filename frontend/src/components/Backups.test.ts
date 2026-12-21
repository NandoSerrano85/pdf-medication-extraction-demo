import { describe, expect, it } from "vitest";
import {
  agoText,
  dayText,
  nextTestDue,
  runLine,
  sizeText,
  stateLine,
  whenText,
  type BackupRun,
  type BackupStatus,
} from "./Backups";

const run = (over: Partial<BackupRun> = {}): BackupRun => ({
  when: "2026-12-18T02:30:00+00:00",
  ok: true,
  file: "medextract-20261218T023000Z.mxb",
  bytes: 5 * 1024 * 1024,
  copied_off: true,
  removed: 1,
  note: "kept 30 days",
  ...over,
});

describe("the admin's backup panel", () => {
  it("says in words whether anything needs the admin", () => {
    const fine: BackupStatus = { reported: true, problems: [] };
    expect(stateLine(fine)).toBe("✓ On schedule, nothing to do");
    expect(stateLine({ ...fine, problems: ["a"] })).toBe("! 1 thing needs you");
    expect(stateLine({ ...fine, problems: ["a", "b"] })).toBe("! 2 things need you");
  });

  it("gives times with the date and the hour, never a bare number", () => {
    expect(whenText("2026-12-18T02:30:00+00:00", "UTC")).toBe("Dec 18, 2026, 2:30 AM");
    expect(dayText("2026-12-08T12:00:00+00:00", "UTC")).toBe("Dec 8, 2026");
    expect(whenText("not a date")).toBe("not a date");
  });

  it("gives ages and sizes with their unit", () => {
    expect([0, 1, 2, 47, 48, 100].map(agoText)).toEqual([
      "less than an hour ago",
      "1 hour ago",
      "2 hours ago",
      "47 hours ago",
      "2 days ago",
      "4 days ago",
    ]);
    expect([null, 512, 2048, 5 * 1024 * 1024, 3 * 1024 ** 3].map(sizeText)).toEqual([
      "size not recorded",
      "512 bytes",
      "2.0 KB",
      "5.0 MB",
      "3.0 GB",
    ]);
  });

  it("works out when the next restore test is due", () => {
    const status: BackupStatus = {
      reported: true,
      problems: [],
      test_every_days: 92,
      last_test: { when: "2026-12-08T12:00:00+00:00", by: "admin", days_ago: 10 },
    };
    expect(nextTestDue(status, "UTC")).toBe("Mar 10, 2027");
    expect(nextTestDue({ ...status, last_test: null })).toBeNull();
  });

  it("describes a run, and says plainly when a copy was not made", () => {
    expect(runLine(run())).toBe("Made, 5.0 MB, copied to the second volume, 1 old backup removed");
    expect(runLine(run({ copied_off: false, removed: 0 }))).toBe(
      "Made, 5.0 MB, NOT copied to the second volume, 0 old backups removed",
    );
    expect(runLine(run({ ok: false, note: "stopped while copying the database" }))).toBe(
      "Failed: stopped while copying the database",
    );
  });
});
