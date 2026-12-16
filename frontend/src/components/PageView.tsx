import { useEffect, useState } from "react";
import { pageImageUrl } from "../api";
import { pageKindLabel } from "../lib/format";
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
  useEffect(() => {
    setLoaded(false);
    setFailed(false);
  }, [caseId, page]);
  useEffect(() => {
    if (jump === 0) return;
    document.querySelector(".sheet")?.scrollIntoView({ block: "center", behavior: "smooth" });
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
        <span className="kind">{pageKindLabel(kind)}</span>
        <span className="count">
          Page {page} of {pageCount}
        </span>
      </div>
      {kind === "handwriting" ? (
        <p className="hand-note">
          Handwriting is often misread. Check every value from this page against the picture.
        </p>
      ) : null}
      <div className={cited ? "sheet cited" : "sheet"}>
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
