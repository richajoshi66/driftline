// node --test deploy/cloudflare
import assert from "node:assert/strict";
import { test } from "node:test";
import worker, { proxy, tick } from "./worker.js";

const env = {
  API_ORIGIN: "https://api.example.run.app",
  TICK_SECRET: "test-only",
  ASSETS: { fetch: async () => new Response("console", { status: 200 }) },
};

test("internal routes are refused at the edge", async () => {
  const response = await worker.fetch(new Request("https://driftline.example/internal/tick", { method: "POST" }), env);
  assert.equal(response.status, 404);
});

test("anything else is the console, and cannot be framed", async () => {
  const response = await worker.fetch(new Request("https://driftline.example/#/cases"), env);
  assert.equal(await response.text(), "console");
  assert.equal(response.headers.get("x-frame-options"), "DENY");
  assert.equal(response.headers.get("x-content-type-options"), "nosniff");
});

test("an API request goes to the API with its path, query, method, body and cookie", async () => {
  let sent;
  const request = new Request("https://driftline.example/api/v1/cases/c1/decision?x=1", {
    method: "POST",
    headers: { Cookie: "driftline_session=abc", "X-CSRF-Token": "t", "Content-Type": "application/json" },
    body: JSON.stringify({ action: "approve" }),
  });
  await proxy(request, env, new URL(request.url), async (r) => {
    sent = r;
    return new Response("{}");
  });
  assert.equal(sent.url, "https://api.example.run.app/api/v1/cases/c1/decision?x=1");
  assert.equal(sent.method, "POST");
  assert.equal(sent.headers.get("cookie"), "driftline_session=abc");
  assert.equal(sent.headers.get("x-csrf-token"), "t");
  assert.equal(sent.headers.get("x-forwarded-host"), "driftline.example");
  assert.equal(sent.headers.get("x-forwarded-proto"), "https");
  assert.equal(await sent.text(), '{"action":"approve"}');
});

test("the cron tick sends the shared secret and fails loudly when refused", async () => {
  let sent;
  await tick(env, async (r) => {
    sent = r;
    return new Response("{}");
  });
  assert.equal(sent.url, "https://api.example.run.app/internal/tick");
  assert.equal(sent.headers.get("x-tick-secret"), "test-only");
  await assert.rejects(tick(env, async () => new Response("", { status: 403 })), /403/);
});
