# 9. One origin on free tiers: a Cloudflare Worker in front of Cloud Run and Neon

Date: 2026-12-26. Status: accepted. Not deployed yet.

## Context

The demo must stay up unattended at no cost, wake quickly after quiet spells, and keep the
guest session cookie first-party, because `SameSite=Lax` and the CSRF design (ADR 8) assume
one origin. Nothing in the service needs an always-on process. Ticks, agent work and decisions
all run inside requests.

## Decision

- **API:** a container on Google Cloud Run, scaling to zero with start-up CPU boost and at most
  two instances. The image carries the released models, the reports, the policy and the
  recorded replays, and mirrors the repository's layout, so every default path holds.
- **Database:** Neon's free plan. It sleeps after five minutes, wakes on the next query, and is
  not deleted for inactivity. The API accepts its printed URL and rewrites it for both drivers.
- **Front door:** one Cloudflare Worker. It serves the built console as static assets, proxies
  `/api/*` to Cloud Run under the same origin, refuses `/internal/*`, adds the security
  headers, and runs the scheduler's tick from a five-minute cron trigger.
- **Deploys:** a manual workflow using Workload Identity Federation, so no Google key file
  exists anywhere. It stops with a clear message until the accounts are configured.
- **Locally,** `docker compose` runs the same images, with nginx doing the Worker's job and a
  small scheduler container doing the cron's. CI builds both images and checks the stack end to
  end.

## Alternatives rejected

- **Console on Cloudflare Pages calling the API's own domain.** That makes the session cookie
  third-party: `SameSite=None`, CORS with credentials, and browsers that block third-party
  cookies. The proxy costs one hop and keeps the security model simple.
- **Render, Railway, Koyeb or Supabase free tiers.** They sleep for long, delete idle
  databases, or no longer offer a free instance (the portfolio's engineering standards list
  each catch).
- **A small always-on VM.** One machine to patch, and free ones are reclaimed when idle.
- **A separate worker process for the agent.** It would cost an always-on instance. Leases and
  the tick already make the request-driven drain safe and resumable.

## Consequences

- The first request after a quiet spell waits for Cloud Run and Neon to wake.
- The API is also reachable at its Cloud Run URL. Everything that matters is enforced in the
  API itself, so this is an accepted risk ([threat model](../THREAT_MODEL.md)).
- Going live needs the accounts, the secrets and one run of the workflow
  ([RUNBOOK.md](../RUNBOOK.md#deploy)).
