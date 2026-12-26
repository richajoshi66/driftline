# Runbook

How to run, deploy, operate and recover Driftline. Commands run from the repository root
unless they say otherwise. Secrets go in a platform's secret store or your shell, never in a
file in this repository.

## Run it on one machine

```bash
docker compose up --build -d
docker compose run --rm seed     # once: downloads the Olist data (about 45 MB) and loads the replay
# open http://localhost:8080
```

The replay starts at midnight on 1 May 2018 and runs at 60×, so the first dataset day takes 24
minutes of wall time. The queue fills as purchases happen, and the first review list opens at
the first dataset midnight. The `scheduler` service ticks every five minutes, which also lets
the agent take cases. Without a model key the agent replays recordings, so a case it starts
stops at the plan and says why. `docker compose down --volumes` removes everything.

For development without containers, see [AGENTS.md](../AGENTS.md#commands).

## Deploy

**Status: configured, not deployed.** The workflow and the edge Worker exist and are tested.
No account has been connected.

The topology:

- **The console** runs on a Cloudflare Worker that serves the built files. It proxies `/api/*`
  to the API on the same origin, refuses `/internal/*`, and ticks the replay every five minutes
  from a cron trigger ([deploy/cloudflare/](../deploy/cloudflare/)).
- **The API** runs on Google Cloud Run, which scales to zero.
- **PostgreSQL** runs on Neon's free plan.

### Once: accounts and settings

You create the accounts. Each step names what to store and where.

1. **Neon.** Create a project with the newest PostgreSQL it offers (CI tests on 18). Copy the
   **pooled** connection string. The API accepts it as printed.
2. **Google Cloud.** Create a project, attach billing, and **set a budget alert first** (for
   example $1). Then:

   ```bash
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com
   gcloud artifacts repositories create driftline --repository-format docker --location <region>
   printf '%s' '<the Neon URL>' | gcloud secrets create driftline-database-url --data-file=-
   python -c "import secrets; print(secrets.token_urlsafe(32), end='')" | gcloud secrets create driftline-session-secret --data-file=-
   python -c "import secrets; print(secrets.token_urlsafe(32), end='')" | gcloud secrets create driftline-tick-secret --data-file=-
   ```

   Create a service account for deploys. Give it Cloud Run Admin, Artifact Registry Writer,
   Service Account User, and Secret Manager Secret Accessor on those three secrets. Then let
   this repository's workflows act as that account through **Workload Identity Federation**,
   following Google's guide for GitHub Actions and restricting it to `richajoshi66/driftline`.
   No key file is created.
3. **GitHub**, in the repository's settings:
   - Variables: `GCP_PROJECT`, `GCP_REGION`, `GCP_WORKLOAD_IDENTITY_PROVIDER` and
     `GCP_SERVICE_ACCOUNT`.
   - Secrets: `CLOUDFLARE_API_TOKEN` (the template "Edit Cloudflare Workers") and
     `CLOUDFLARE_ACCOUNT_ID`.
4. **Load the replay into Neon**, from `apps/api` on your machine. The data is already
   downloaded there:

   ```bash
   DRIFTLINE_DATABASE_URL='<the Neon URL>' uv run alembic upgrade head
   DRIFTLINE_DATABASE_URL='<the Neon URL>' uv run python -m driftline.sim.world seed
   ```

### Each deploy

Actions → **deploy** → Run workflow, on `main`. The workflow:

1. Builds the API image, pushes it tagged with the commit, and deploys it to Cloud Run. The
   container runs migrations on start, and the workflow checks `/health`.
2. Builds the console and deploys the Worker, pointing it at the new API.

After the first deploy, give the Worker the tick secret, with the same value as
`driftline-tick-secret`:

```bash
cd deploy/cloudflare && npx wrangler secret put TICK_SECRET
```

**Check it:** open the Worker's URL. The header shows a guest and its live runs, the clock
moves, and `https://<worker>/internal/tick` answers 404.

### Roll back

Cloud Run keeps every revision:

```bash
gcloud run revisions list --service driftline-api --region <region>
gcloud run services update-traffic driftline-api --region <region> --to-revisions <revision>=100
```

The Worker: `npx wrangler rollback` in `deploy/cloudflare`. Migrations only ever add columns
and tables, so an older API runs on a newer schema.

## Turn on the real model

1. Create a Gemini API key in Google AI Studio, with a spending cap if billing is ever enabled.
   The free tier allows about 200 calls a day for the lite model. Free-tier prompts may be used
   by Google, and Driftline sends only public dataset fields and simulated carrier text.
2. Locally, put it in `apps/api/.env` as `DRIFTLINE_GEMINI_API_KEY`, never in chat or a
   committed file.
3. Record the suite run, which costs about 160 calls: from `apps/api`, run
   `uv run python -m evals.agent.run --planner gemini --mode record --write`. Commit the
   recordings and results, then hand-review the judge's labels
   ([evals/agent/README.md](../apps/api/evals/agent/README.md)) before publishing any figure.
4. Deployed: store the key as `driftline-gemini-api-key` in Secret Manager, set the repository
   variable `DRIFTLINE_MODEL_MODE` to `live`, and deploy. The daily budget
   (`DRIFTLINE_MODEL_CALLS_PER_DAY`, 150) refuses calls before they are made. When it is spent,
   cases pause as `budget` and resume when the window has room.

## Rotate a secret

| Secret | How | Effect |
|---|---|---|
| Gemini key | Create a new key in AI Studio, add a new version of `driftline-gemini-api-key`, deploy, then delete the old key | None |
| Session secret | Add a new version of `driftline-session-secret` and deploy | Every visitor gets a new session. A page left open fetches a new token and retries once |
| Tick secret | Add a new version of `driftline-tick-secret`, deploy, then `wrangler secret put TICK_SECRET` with the same value | Ticks fail with 403 between the two steps, and visits still advance the replay |
| Database password | Reset it in Neon, add a new version of `driftline-database-url`, deploy | Requests fail until the new revision serves |
| Cloudflare token | Create a new one, replace `CLOUDFLARE_API_TOKEN`, revoke the old one | None |
| OTLP headers | Replace `DRIFTLINE_OTEL_HEADERS` where it is set | Spans stop exporting until updated |

A leaked secret: rotate it first, then check what it could reach. The Gemini key's worst case
is its quota. The session secret's is forged sessions, which can decide cases as any visitor
and nothing more. The tick secret's is extra ticks, and ticks never queue.

## Monthly retraining

`.github/workflows/retrain.yml` runs on the first of each month and on demand. It re-releases
the models from the downloaded data and re-runs the drift study, then opens a pull request if
anything changed. Opening the pull request needs **Settings → Actions → General → Workflow
permissions → "Allow GitHub Actions to create and approve pull requests"**. Without it the
workflow pushes the branch and says so in its summary. The data is a fixed historical release,
so "no changes" is the expected result. It shows the release reproduces on a clean machine.

## Traces

Set `DRIFTLINE_OTEL_ENDPOINT` to an OTLP/HTTP traces endpoint, in full: the exporter uses it
as given. Langfuse's is `https://cloud.langfuse.com/api/public/otel/v1/traces`. Set `DRIFTLINE_OTEL_HEADERS` to its
authorisation header, for Langfuse `Authorization=Basic <base64 of public:secret key>`. Each
case step shows its trace id, so a step leads straight to its trace. Spans carry identifiers
and counts, never prompts or messages.

## When something is wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| First request after a quiet spell takes seconds | Cloud Run and Neon were asleep | Nothing. Both wake on the request |
| Every case says "stopped before planning" | Replay mode without a recording for the case | Expected without a key. See "Turn on the real model" |
| Cases blocked as `budget` | The day's model calls are spent | They resume as the 24-hour window frees calls. Raise `DRIFTLINE_MODEL_CALLS_PER_DAY` only within the provider's quota |
| The clock does not move | No visits and no ticks | Check the Worker's cron trigger and the tick secret. A 403 in its logs means the secrets differ |
| The scheduler's tick answers `busy: true` | A tick was already running | Nothing. The running tick does the work ([postmortem 2](postmortems/0002-ticks-queued-behind-the-lock.md)) |
| The API will not start: "a recorded replay is missing" or a SHA-256 mismatch | The image lost files it serves, or a model artefact changed | Rebuild from a clean checkout. `uv run python -m driftline.ml.release --check` must pass |
| The API will not start: `DRIFTLINE_SESSION_SECRET must be set` | Preview or production without the session secret | Create the secret (see "Once: accounts and settings") |
| The replay looks wrong after changing its settings | A changed speed or window starts a new epoch, by design | `uv run python -m driftline.sim.world restart` from `apps/api` starts it clean |
