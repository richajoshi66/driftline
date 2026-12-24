// The only module that makes requests (enforced by eslint `no-restricted-globals`).
import type { z } from "zod";
import { ErrorEnvelope } from "./schemas";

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

export async function request<S extends z.ZodType>(path: string, schema: S): Promise<z.infer<S>> {
  let response: Response;
  try {
    response = await fetch(url(path), { headers: { Accept: "application/json" } });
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
