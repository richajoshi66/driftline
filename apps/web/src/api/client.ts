// The only module that makes requests (enforced by eslint `no-restricted-globals`).
import type { z } from "zod";
import { ErrorEnvelope, Session } from "./schemas";

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? "";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function url(path: string): string {
  return `${BASE}${path}`;
}

interface Init {
  method?: "GET" | "POST";
  headers?: Record<string, string>;
  body?: string;
}

export async function request<S extends z.ZodType>(
  path: string,
  schema: S,
  init: Init = {},
): Promise<z.infer<S>> {
  let response: Response;
  try {
    response = await fetch(url(path), {
      ...init,
      headers: { Accept: "application/json", ...init.headers },
    });
  } catch {
    throw new ApiError(0, "network", "The API is not reachable. Is it running on port 8000?");
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const parsed = ErrorEnvelope.safeParse(body);
    if (parsed.success) {
      throw new ApiError(response.status, parsed.data.error.code, parsed.data.error.message);
    }
    throw new ApiError(response.status, "unexpected", `The API answered ${response.status}.`);
  }
  return schema.parse(body);
}

// Every write carries the session's CSRF token: the API compares it with the
// one bound to the session cookie, which another site's form cannot read.
let csrfToken: string | null = null;

/** Remember the token from the latest GET /api/v1/session. */
export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

/** The session as the API sees it; the first call also sets the cookie. */
export async function loadSession(): Promise<Session> {
  const session = await request("/api/v1/session", Session);
  csrfToken = session.csrf_token;
  return session;
}

async function token(): Promise<string> {
  return csrfToken ?? (await loadSession()).csrf_token;
}

/** POST a JSON body with the CSRF token; the answer is checked like any other.
 * A stale token (the session expired, or the API's secret changed) is fetched
 * again once. */
export async function send<S extends z.ZodType>(
  path: string,
  body: unknown,
  schema: S,
): Promise<z.infer<S>> {
  const post = async () =>
    request(path, schema, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": await token() },
      body: JSON.stringify(body),
    });
  try {
    return await post();
  } catch (error) {
    if (!(error instanceof ApiError) || error.code !== "csrf") throw error;
    await loadSession();
    return post();
  }
}
