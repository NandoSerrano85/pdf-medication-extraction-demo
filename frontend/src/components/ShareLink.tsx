import { useRef, useState } from "react";
import { packetLink } from "../lib/route";

// Copies a link to the open packet, to send to a colleague. The link holds
// the packet's number only. Whoever opens it signs in first, and sees the
// packet only if their role allows it.
export function ShareLink({ caseId }: { caseId: string }) {
  // null until asked, then whether the browser copied it.
  const [copied, setCopied] = useState<boolean | null>(null);
  const box = useRef<HTMLInputElement>(null);
  const link = packetLink(window.location.origin, window.location.pathname, caseId);

  async function copy() {
    let done = false;
    try {
      await navigator.clipboard.writeText(link);
      done = true;
    } catch {
      // The browser would not copy. The link is shown to copy by hand.
    }
    setCopied(done);
    if (!done) window.requestAnimationFrame(() => box.current?.select());
  }

  return (
    <div className="share-link">
      <button
        type="button"
        className="btn"
        title="Whoever opens the link signs in first, and sees the packet only if their role allows it."
        onClick={() => void copy()}
      >
        {copied ? "Link copied" : "Copy link to this packet"}
      </button>
      {/* Said aloud, and shown when the browser would not copy. The button
          itself shows the result, so the cards do not grow. */}
      <p role="status" className={copied === false ? undefined : "said-only"}>
        {copied === null
          ? ""
          : copied
            ? "Link copied. Whoever opens it signs in first."
            : "Copy the link from the box. Whoever opens it signs in first."}
      </p>
      {copied === false ? (
        <label className="named-field">
          <span>Link to this packet</span>
          <input ref={box} type="text" readOnly value={link} onFocus={(event) => event.target.select()} />
        </label>
      ) : null}
    </div>
  );
}
