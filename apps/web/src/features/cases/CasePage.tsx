import { ApiError } from "../../api/client";
import { useCase, useRunCase, useSession } from "../../api/hooks";
import type { CaseDetail } from "../../api/schemas";
import { Failure, Loading, message } from "../../components/States";
import { ACTION, KIND, brl, caseState, describe, isWaiting } from "../../lib/cases";
import { count, datasetTime, percent, promisedDay } from "../../lib/format";
import { href } from "../../lib/route";
import { DecisionCard, OptionCard } from "./DecisionCard";
import { Timeline } from "./Timeline";

function Facts({ detail }: { detail: CaseDetail }) {
  const c = detail.case;
  return (
    <dl className="facts">
      <div>
        <dt>Why it opened</dt>
        <dd>{KIND[c.kind]}</dd>
      </div>
      <div>
        <dt>Opened</dt>
        <dd>{datasetTime(c.opened_at)}</dd>
      </div>
      <div>
        <dt>Promised day</dt>
        <dd>{promisedDay(detail.promised_end)}</dd>
      </div>
      <div>
        <dt>Route</dt>
        <dd>
          {detail.seller_state} → {detail.customer_state}
        </dd>
      </div>
      <div>
        <dt>Category</dt>
        <dd>{detail.category.replaceAll("_", " ")}</dd>
      </div>
      {detail.total_price !== null && (
        <div>
          <dt>Order value</dt>
          <dd>{brl(detail.total_price)}</dd>
        </div>
      )}
      {c.p_late !== null && (
        <div>
          <dt>Risk when it opened</dt>
          <dd>
            {percent(c.p_late)} <span className="muted">({c.model_version})</span>
          </dd>
        </div>
      )}
      <div>
        <dt>Severity</dt>
        <dd>{c.severity}</dd>
      </div>
    </dl>
  );
}

function Outcome({ detail }: { detail: CaseDetail }) {
  const decided = detail.decisions.filter((d) => d.action !== "timeout");
  const done = new Set(detail.effects.map((e) => e.idempotency_key));
  return (
    <section className="panel" aria-labelledby="outcome-title">
      <div className="panel-head">
        <h2 id="outcome-title">Outcome</h2>
      </div>
      {detail.case.note && <p className="note">{detail.case.note}</p>}
      {decided.map((d) => (
        <p key={d.decided_at + d.action} className="muted">
          {d.action === "reject"
            ? "Rejected"
            : d.action === "edit"
              ? "Edited and approved"
              : "Approved"}{" "}
          by the {d.actor_role} on {datasetTime(d.decided_at)}
          {d.reason && `: ${d.reason}`}
        </p>
      ))}
      {detail.actions.length > 0 && (
        <ul className="done" aria-label="Actions carried out">
          {detail.actions.map((a) => (
            <li key={a.idempotency_key}>
              <span
                className={`pill is-${a.status === "done" ? "good" : a.status === "failed" ? "critical" : "neutral"}`}
              >
                {a.status}
              </span>{" "}
              {ACTION[a.kind] ?? a.kind}
              <span className="muted">
                {" "}
                · key {a.idempotency_key.slice(0, 10)}
                {a.attempts > 1 && ` · ${String(a.attempts)} attempts, done once`}
                {done.has(a.idempotency_key) ? " · confirmed outside" : " · not seen outside"}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Proposals({ detail }: { detail: CaseDetail }) {
  const approved = detail.decisions.find((d) => d.action === "approve" || d.action === "edit");
  return (
    <section className="panel" aria-labelledby="options-title">
      <div className="panel-head">
        <h2 id="options-title">Options the agent proposed</h2>
      </div>
      <ul className="options-list">
        {detail.proposals.map((p) => (
          <li
            key={p.position}
            className={`option${approved?.proposal_position === p.position ? " is-chosen" : ""}`}
          >
            <OptionCard proposal={p} />
            {approved?.proposal_position === p.position && approved.actions && (
              <p className="chosen-note">
                Chosen{approved.action === "edit" ? ", with edits: " : ": "}
                {approved.actions.map(describe).join(", ") || "no actions"}
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Wall-clock time in the visitor's own zone: the run limit counts real hours. */
function wallTime(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function runFailure(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) {
    return "The agent has already started on this case. The page shows what it did.";
  }
  return message(error);
}

/** An unstarted case: a visitor may start the agent on it now, a few times a day. */
function NotStarted({ id }: { id: string }) {
  const session = useSession();
  const run = useRunCase(id);
  const left = session.data?.live_runs_left ?? 0;
  const replaying = session.data?.model_mode === "replay";
  return (
    <section className="banner run" aria-labelledby="run-title">
      <h2 id="run-title" className="run-title">
        Not started
      </h2>
      <p>
        The agent investigates at most 10 cases a day, newest first, and has not reached this one.
        You can start it now.
      </p>
      {replaying && (
        <p className="muted">
          This deployment replays recorded model replies instead of calling a model, and this case
          has none, so the agent will stop before planning and say why.
        </p>
      )}
      <div className="run-row">
        <button
          type="button"
          className="button primary"
          disabled={!session.data || left === 0 || run.isPending}
          onClick={() => {
            run.mutate();
          }}
        >
          {run.isPending ? "Running the agent…" : "Run the agent now"}
        </button>
        {session.data && (
          <p className="muted" aria-live="polite">
            {left > 0
              ? `${count(left, "live run")} left of ${String(session.data.live_runs_per_day)} today`
              : session.data.next_run_at
                ? `No live runs left. The next frees up at ${wallTime(session.data.next_run_at)}.`
                : "No live runs left today."}
          </p>
        )}
      </div>
      {run.isError && (
        <p className="hint is-warning" role="alert">
          {runFailure(run.error)}
        </p>
      )}
    </section>
  );
}

export function CasePage({ id }: { id: string }) {
  const query = useCase(id);

  return (
    <main className="case-page" id="main" tabIndex={-1} aria-labelledby="case-title">
      <p>
        <a className="back" href={href({ view: "cases", group: "waiting" })}>
          ← Cases
        </a>
      </p>
      {query.isPending ? (
        <Loading label="Loading the case" />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <CaseBody detail={query.data} />
      )}
    </main>
  );
}

function CaseBody({ detail }: { detail: CaseDetail }) {
  const c = detail.case;
  const state = caseState(c);
  const waiting = isWaiting(c.state);
  return (
    <>
      <div className="case-head">
        <h1 id="case-title">
          Order <span className="order-id">{c.order_id.slice(0, 12)}</span>
        </h1>
        <span className={`pill is-${state.tone}`}>{state.label}</span>
      </div>
      <Facts detail={detail} />

      {c.blocked_reason && (
        <div className="banner is-warning" role="note">
          <p>
            The agent stopped before planning: there is no recorded model reply for this case, and
            this deployment replays recordings instead of calling a model. It runs again when a
            model key is set.
          </p>
          <p className="mono">{c.blocked_reason}</p>
        </div>
      )}
      {c.state === "opened" && !c.blocked_reason && <NotStarted id={c.id} />}

      {waiting && <DecisionCard key={c.state} detail={detail} />}
      {!waiting && detail.proposals.length > 0 && <Proposals detail={detail} />}
      {(detail.decisions.length > 0 || c.note) && <Outcome detail={detail} />}
      <Timeline steps={detail.steps} totals={detail.totals} />
    </>
  );
}
