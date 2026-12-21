import { scrollStyle } from "../lib/motion";
import { useEffect, useState } from "react";
import { pageImageUrl } from "../api";
import { pageKindLabel } from "../lib/format";
import { pageButtons } from "../lib/review";
import type { Rect } from "../types";

interface Props {
  caseId: string;
  stamp: string;
  page: number;
  pageCount: number;
  kind: string;
  // The earlier page this one repeats, when it is a copy.
  copyOf: number | null;
  rects: Rect[];
  cited: boolean;
  snippet: string;
  jump: number;
  onPage: (page: number) => void;
  // The packet's own title, shown small beside the page count.
  label?: string;
}

export function PageView({
  caseId,
  stamp,
  page,
  pageCount,
  kind,
  copyOf,
  rects,
  cited,
  snippet,
  jump,
  onPage,
  label,
}: Props) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  // 1 fits the page to the column. Larger steps are for small or handwritten text.
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [caseId, page]);
  useEffect(() => {
    if (jump === 0) return;
    document.querySelector(".sheet")?.scrollIntoView({ block: "center", behavior: scrollStyle() });
  }, [jump]);

  return (
    <div className="sheet-wrap">
      <div className="pager">
        <button type="button" onClick={() => onPage(page - 1)} disabled={page <= 1}>
          Previous
        </button>
        <button type="button" onClick={() => onPage(page + 1)} disabled={page >= pageCount}>
          Next
        </button>
        <span className="page-numbers" role="group" aria-label="Go to page">
          {pageButtons(page, pageCount).map((number, index) =>
            number === 0 ? (
              <span key={`gap-${index}`} className="gap" aria-hidden="true">
                …
              </span>
            ) : (
              <button
                key={number}
                type="button"
                className={number === page ? "num current" : "num"}
                aria-label={`Page ${number} of ${pageCount}`}
                aria-current={number === page ? "page" : undefined}
                onClick={() => onPage(number)}
              >
                {number}
              </button>
            ),
          )}
        </span>
        {copyOf ? (
          <button type="button" className="kind copy" onClick={() => onPage(copyOf)}>
            Copy of page {copyOf}
          </button>
        ) : null}
        <span className="zoom" role="group" aria-label="Zoom">
          <button
            type="button"
            className="num"
            aria-label="Zoom out"
            disabled={zoom <= 1}
            onClick={() => setZoom((value) => Math.max(1, value - 0.25))}
          >
            −
          </button>
          <button
            type="button"
            className="num"
            aria-label="Zoom in"
            disabled={zoom >= 2.5}
            onClick={() => setZoom((value) => Math.min(2.5, value + 0.25))}
          >
            +
          </button>
          <button type="button" className="num fit" disabled={zoom === 1} onClick={() => setZoom(1)}>
            Fit
          </button>
        </span>
      </div>
      <p className="page-meta">
        {label ? <strong>{label}</strong> : null}
        {label ? " · " : ""}Page {page} of {pageCount} · {pageKindLabel(kind)}
        {zoom > 1 ? ` · ${Math.round(zoom * 100)}%` : ""}
      </p>
      {kind === "handwriting" ? (
        <p className="hand-note">
          Handwriting is often misread. Check every value from this page against the picture.
        </p>
      ) : null}
      <div className="sheet-scroll">
      <div className={cited ? "sheet cited" : "sheet"} style={zoom > 1 ? { width: `${zoom * 100}%` } : undefined}>
        {!loaded ? (
          <div className="sheet-loading">{failed ? "This page could not be shown." : "Loading page…"}</div>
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
