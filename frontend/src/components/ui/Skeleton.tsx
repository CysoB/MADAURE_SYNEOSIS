/** Shape of what is loading. Screen readers get one sentence, not the empty boxes. */
export function Skeleton({ lines = 3, label = "Chargement" }: { lines?: number; label?: string }) {
  return (
    <div role="status" className="space-y-2 p-3">
      <span className="sr-only">{label}…</span>
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} aria-hidden className="skeleton h-3.5 rounded" style={{ width: `${92 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  );
}
