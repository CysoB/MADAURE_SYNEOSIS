/** Animation loop capped at 60 frames a second (144 Hz screens gain nothing here) that stops
 * while the tab is hidden. Returns the function that ends it. */
export function runFrames(draw: (time: number) => void, fps = 60): () => void {
  const step = 1000 / fps;
  let frame = 0;
  let last = -Infinity;
  const tick = (time: number) => {
    frame = requestAnimationFrame(tick);
    if (time - last < step - 1) return;
    last = time;
    draw(time);
  };
  const start = () => {
    cancelAnimationFrame(frame);
    if (!document.hidden) frame = requestAnimationFrame(tick);
  };
  document.addEventListener("visibilitychange", start);
  start();
  return () => {
    cancelAnimationFrame(frame);
    document.removeEventListener("visibilitychange", start);
  };
}

/** 1 for an event just reported, down to 0.3 after 24 h. An unknown date is not « recent ». */
export function freshness(iso: string | null | undefined, now: number): number {
  const at = iso ? Date.parse(iso) : NaN;
  if (Number.isNaN(at)) return 0.3;
  const hours = Math.max(0, (now - at) / 3600_000);
  return Math.max(0.3, 1 - (hours / 24) * 0.7);
}
