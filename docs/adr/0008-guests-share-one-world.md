# 8. Guests share one world and its decisions, with signed sessions and recorded replays

Date: 2026-12-25. Status: accepted.

## Context

Milestone 9 opens the console to visitors who do not sign in. They can decide cases, start the
agent, and step through recorded runs. Four constraints shape this:

- The free Gemini tier allows about 200 calls a day for the whole service.
- Hosting is free tier: one small API instance and one small database.
- Writes need protection from cross-site requests.
- A visitor must never mistake a scripted run for a language model's work.

The blueprint planned per-visitor overlays: each guest's approvals would apply only in that
guest's own view of the world.

## Decisions are shared, not overlaid

Options: (1) a per-visitor overlay of decisions on the shared world, (2) one shared world where
a decision is final for everyone, (3) a separate world per visitor.

Chosen: **2**. Overlays were cut for three reasons:

- **They break the thing being demonstrated.** A decision resumes the case graph. It executes
  idempotent actions, writes effects to the simulated outside world, and ends the case. An
  overlay would need a private copy of the graph's checkpoint, the effects and the case state
  for each visitor: a fork of the world, not a view of it.
- **They multiply model calls.** Each visitor's fork would plan again, and the call budget is
  shared.
- **The collision they prevent is already handled.** Two visitors deciding the same case at
  once get a 409 from the existing conflict check, and the second sees what the first decided.

Option 3 multiplies storage and ticks by the number of visitors on a free-tier database.

What the shared world gives up: a visitor may find that someone else has already decided the
case they opened. The case page then shows the decision, the role it was made as, and when. Each decision
records the visitor's id.

## Sessions without a session table

A visitor's first request sets a cookie holding a random 128-bit id and its HMAC-SHA256
signature. The cookie is `HttpOnly`, `SameSite=Lax`, and `Secure` when deployed. Writes also
need an `X-CSRF-Token` header: an HMAC of the same id under a separate label. The console
fetches the token from `GET /api/v1/session` and keeps it in memory. The server stores nothing,
because the id can be verified from the secret alone. `DRIFTLINE_SESSION_SECRET` is required in
preview and production, and a missing secret stops start-up.

Rejected alternatives:

- **A sessions table.** Every write would do a database read for nothing the signature does not
  already prove.
- **A plain double-submit cookie.** A token the page reads from a cookie can be planted by a
  sibling subdomain. A token derived from the signed id cannot.
- **A sign-in.** It is out of scope for a portfolio demo and asks visitors for an account.

The console and API share one origin (the web host proxies `/api`), so `SameSite=Lax` sends the
cookie with the console's own requests and not with another site's POST.

## Live runs: a courtesy limit under the real one

`POST /api/v1/cases/{id}/run` lets a visitor start the agent on a case it has not reached. Each
visitor gets 5 a day. The case is locked, checked, leased and counted in one transaction, so two
visitors, or a visitor and the scheduler, cannot start the same case twice. Clearing the cookie
makes a new visitor, so the per-visitor limit only keeps one person from spending everyone's
share by accident. The service-wide model-call budget (ADR 7) is the limit that holds. In replay
mode, which is what runs without a key, a case with no recording stops before planning and says
so. The console warns about this before the button is pressed.

## Replays are recorded scenario runs, labelled as scripted

`GET /api/v1/replays` serves 12 runs of the scenario suite: 10 with the reference planner and 2
with the hostile planner. They are recorded as files, with steps, options, policy refusals,
decisions, effects and grades. The service never runs them, so they cost nothing. CI runs them
again (`python -m evals.agent.replays --check`) and fails if one no longer matches its recording
or has a safety failure. Every replay names its planner, and the page says that no language
model made the run.

Rejected: recordings of a real model. None exists until a key and a quota allow the recorded
suite run. A scripted run that says it is scripted is honest, and a "model" run that was
scripted would not be.

## Ticks never queue

Load testing found that visitor-triggered ticks waiting on the advisory lock exhausted the
connection pool ([postmortem 2](../postmortems/0002-ticks-queued-behind-the-lock.md)). A tick
now tries the lock and moves on if another tick holds it. The scheduler gets `busy: true`, and a
visitor reads what is committed, which is at most one tick behind. The alternative, a larger
pool, only raises the number of requests that can wait.

## Consequences

- A visitor id is recorded on decisions and live runs. It identifies a browser, not a person.
- Rotating `DRIFTLINE_SESSION_SECRET` signs everyone out. The console fetches a new session and
  retries once when a write is refused for its token.
- The Redis Streams adapter planned for the load test moved to version 1.1, as the blueprint's
  cut line allows. The load test ran against PostgreSQL.
