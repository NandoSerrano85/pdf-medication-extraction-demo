import type { UploadStatus } from "../api";

// How long the screen keeps asking about files that are being read. After
// that it stops asking. The server keeps reading, and the file still shows
// in the list the next time the list is loaded.
export const ASK_LIMIT_MS = 15 * 60 * 1000;

// How long to wait before asking again: quick at first, then every 3 seconds.
// A PDF is usually read within a second or two. A long scan can take a minute.
export function nextDelay(asked: number): number {
  return Math.min(500 * 2 ** asked, 3000);
}

export function anyReading(uploads: UploadStatus[]): boolean {
  return uploads.some((item) => item.status === "reading");
}

// Files that were being read a moment ago and are in neither list now have
// been read: they are cases, and the case list needs loading again.
export function finished(before: UploadStatus[], now: UploadStatus[]): string[] {
  const still = new Set(now.map((item) => item.case_id));
  return before
    .filter((item) => item.status === "reading" && !still.has(item.case_id))
    .map((item) => item.case_id);
}

// The heading of the one block that stands for every file being read.
export function readingTitle(count: number): string {
  return count === 1 ? "Reading 1 file" : `Reading ${count.toLocaleString("en-US")} files`;
}

// What to do meanwhile, under that heading.
export function readingLine(count: number, stoppedAsking = false): string {
  if (stoppedAsking) return "Still being read. Reload the page to check again.";
  return count === 1
    ? "You can keep working. It joins the list when it is ready."
    : "You can keep working. Each file joins the list when it is ready.";
}

// How many files being read the server counted. An older answer without the
// count falls back to the rows that were sent.
export function readingCount(uploads: UploadStatus[], reading?: number): number {
  const shown = uploads.filter((item) => item.status === "reading").length;
  return Math.max(shown, reading ?? 0);
}

// Failed files the server did not send a row for.
export function failedNotShown(uploads: UploadStatus[], more: number, reading: number): number {
  const shown = uploads.filter((item) => item.status === "reading").length;
  return Math.max(0, more - Math.max(0, reading - shown));
}

// How many failed files show before the rest fold away.
export const FAILED_SHOWN = 2;

// The line under a file's name while it waits in the list.
export function uploadLine(item: UploadStatus, stoppedAsking = false): string {
  if (item.status === "failed") return item.detail || "This file could not be read.";
  return readingLine(1, stoppedAsking);
}
