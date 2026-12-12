import createClient from "openapi-fetch";

import type { components, paths } from "./api-types";

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:28000";

export const api = createClient<paths>({ baseUrl: API_BASE });

export type Schemas = components["schemas"];
export type EventOut = Schemas["EventOut"];
export type EventDetail = Schemas["EventDetail"];
export type QAResponse = Schemas["QAResponse"];
export type AnswerClaim = Schemas["AnswerClaim"];
export type Citation = Schemas["Citation"];
export type SourceOut = Schemas["SourceOut"];
export type GraphOut = Schemas["GraphOut"];

/** Returns the payload or throws: TanStack Query handles errors and retries. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (data === undefined) {
    const detail =
      error && typeof error === "object" && "detail" in error ? String(error.detail) : "";
    throw new Error(`API ${response.status}${detail ? ` : ${detail}` : ""}`);
  }
  return data;
}
