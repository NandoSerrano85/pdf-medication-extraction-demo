import { scrollStyle } from "../lib/motion";
import { useState, type ReactNode } from "react";

// A section of read-only context that folds to its heading. It starts open
// when something in it needs a person, and shut when it is only background,
// so the values to act on stay near the top of the column.
export function Fold({
  id,
  className,
  startOpen = true,
  head,
  children,
}: {
  id?: string;
  className: string;
  startOpen?: boolean;
  head: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(startOpen);
  return (
    <details
      id={id}
      className={`findings fold ${className}`}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="med-head">{head}</summary>
      {children}
    </details>
  );
}

// Open a folded section and bring it into view.
export function showSection(id: string) {
  const section = document.getElementById(id);
  if (!section) return;
  if (section instanceof HTMLDetailsElement) section.open = true;
  section.scrollIntoView({ block: "start", behavior: scrollStyle() });
}
