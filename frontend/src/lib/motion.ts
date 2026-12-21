// Smooth scrolling is movement. A person who asked their device for reduced
// motion gets an instant jump.
export function scrollStyle(): ScrollBehavior {
  if (typeof window === "undefined" || !window.matchMedia) return "auto";
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}
