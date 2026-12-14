/** Analyst corpus opens on 1 September 2026. Earlier reference dates stay in the database
 * but are outside the chronology the interface explores. */
export const CORPUS_START = new Date("2026-09-01T00:00:00.000Z");

/** A major event is widely reported or confirmed by several independent origins. */
export function isMajor(confirmation: string, origins: number): boolean {
  return confirmation === "widely_reported" || origins >= 3;
}
