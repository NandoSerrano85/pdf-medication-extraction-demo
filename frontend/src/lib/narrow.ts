import { useEffect, useState } from "react";

// The width below which the screen is one column that scrolls as one page.
// It matches the one-column rule in styles.css.
export const NARROW = "(max-width: 1100px)";

// True on a phone or tablet. There the values come before the page, so the
// work is on the first screen, and the order on screen is the order a
// keyboard or screen reader meets.
export function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && Boolean(window.matchMedia?.(NARROW).matches),
  );
  useEffect(() => {
    const query = window.matchMedia?.(NARROW);
    if (!query) return;
    const update = () => setNarrow(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return narrow;
}
