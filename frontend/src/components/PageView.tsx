import { useEffect, useRef, useState } from "react";
import { pageImageUrl } from "../api";
import type { Rect } from "../types";

interface Props {
  caseId: string;
  stamp: string;
  page: number;
  pageCount: number;
  kind: string;
  rects: Rect[];
  cited: boolean;
  snippet: string;
  jump: number;
  onPage: (page: number) => void;
}

// Fit width is 1. The larger steps are for small print on a scanned page.
const ZOOMS = [1, 1.25, 1.5, 2];

function scrollBehavior(): ScrollBehavior {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}

export function PageView({
  caseId,
  stamp,
  page,
  pageCount,
  kind,
  rects,
  cited,
  snippet,
  jump,
  onPage,
}: Props) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(1);
  const sheet = useRef<HTMLDivElement>(null);
  // Set when a value is clicked, cleared once its highlight has been shown.
  const wanted = useRef(false);
  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [caseId, page]);
  useEffect(() => {
    setZoom(1);
  }, [caseId]);
  useEffect(() => {
    if (jump > 0) wanted.current = true;
  }, [jump]);
  // Bring the highlighted words into the middle of the window, not just the
  // page. The boxes arrive a moment after the click, so until they do the
  // page itself is brought into view.
  useEffect(() => {
    if (!wanted.current || !loaded) return;
    const mark = sheet.current?.querySelector(".hl");
    if (mark) {
      wanted.current = false;
      mark.scrollIntoView({ block: "center", inline: "center", behavior: scrollBehavior() });
    } else {
      sheet.current?.scrollIntoView({ block: "nearest", behavior: scrollBehavior() });
    }
  }, [jump, loaded, rects]);

  const step = ZOOMS.indexOf(zoom);

  return (
    <div className="sheet-wrap">
      <div className="pager">
        <button type="button" onClick={() => onPage(page - 1)} disabled={page <= 1}>
          Previous
        </button>
        <button type="button" onClick={() => onPage(page + 1)} disabled={page >= pageCount}>
          Next
        </button>
        <span className="count">
          Page {page} of {pageCount}
        </span>
        <span className="kind">{kind === "ocr" ? "Scanned page" : "Typed page"}</span>
        <span className="zoom" role="group" aria-label="Page size">
          <button type="button" onClick={() => setZoom(ZOOMS[step - 1])} disabled={step <= 0}>
            Zoom out
          </button>
          <button type="button" onClick={() => setZoom(1)} disabled={zoom === 1}>
            Fit width
          </button>
          <button
            type="button"
            onClick={() => setZoom(ZOOMS[step + 1])}
            disabled={step >= ZOOMS.length - 1}
          >
            Zoom in
          </button>
        </span>
      </div>
      <div className="sheet-scroll">
        <div
          ref={sheet}
          className={cited ? "sheet cited" : "sheet"}
          style={{ width: `${zoom * 100}%` }}
        >
          {!loaded ? (
            <div className="sheet-loading">
              {failed ? "This page could not be shown." : "Loading page…"}
            </div>
          ) : null}
          <img
            key={`${caseId}-${page}`}
            src={pageImageUrl(caseId, page, stamp)}
            alt={`Page ${page} of the packet`}
            className={loaded ? "" : "pending"}
            onLoad={() => setLoaded(true)}
            onError={() => setFailed(true)}
          />
          {rects.map((rect, index) => (
            <span
              key={`${rect.x}-${rect.y}-${index}`}
              className="hl"
              style={{
                left: `${rect.x * 100}%`,
                top: `${rect.y * 100}%`,
                width: `${rect.w * 100}%`,
                height: `${rect.h * 100}%`,
              }}
            />
          ))}
        </div>
      </div>
      <p className="snippet">
        {snippet ? (
          <>
            Highlighted on the page: <q>{snippet}</q>
          </>
        ) : (
          "Click any value on the right to see where it came from."
        )}
      </p>
    </div>
  );
}
