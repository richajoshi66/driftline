// The console's front door on Cloudflare: the built console as static assets,
// /api proxied to the API on Cloud Run under the same origin (so the session
// cookie is first-party and SameSite=Lax holds), /internal refused, and the
// scheduler's cron trigger.
//
// Bindings (wrangler.toml and the deploy workflow): ASSETS, API_ORIGIN, and the
// secret TICK_SECRET.

/** The same headers nginx adds locally: no sniffing, no framing, a short referrer. */
const HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "strict-origin-when-cross-origin",
};

export function secure(response) {
  const out = new Response(response.body, response);
  for (const [name, value] of Object.entries(HEADERS)) out.headers.set(name, value);
  return out;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname.startsWith("/internal/")) {
      return secure(new Response("Not found", { status: 404 }));
    }
    if (url.pathname.startsWith("/api/")) return secure(await proxy(request, env, url));
    return secure(await env.ASSETS.fetch(request));
  },

  async scheduled(_controller, env, ctx) {
    ctx.waitUntil(tick(env));
  },
};

/** Forward a request to the API, unchanged but for where it goes. */
export async function proxy(request, env, url, send = fetch) {
  const target = new URL(url.pathname + url.search, env.API_ORIGIN);
  const headers = new Headers(request.headers);
  headers.delete("host");
  headers.set("X-Forwarded-Host", url.host);
  headers.set("X-Forwarded-Proto", url.protocol.slice(0, -1));
  const init = { method: request.method, headers, redirect: "manual" };
  if (request.body) {
    init.body = request.body;
    init.duplex = "half";
  }
  return send(new Request(target, init));
}

/** The scheduler: advance the replay and let the agent take cases. */
export async function tick(env, send = fetch) {
  const response = await send(
    new Request(new URL("/internal/tick", env.API_ORIGIN), {
      method: "POST",
      headers: { "X-Tick-Secret": env.TICK_SECRET },
    }),
  );
  if (!response.ok) throw new Error(`the tick answered ${response.status}`);
  return response;
}
