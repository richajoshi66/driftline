import { useCaseMetrics } from "../../api/hooks";
import { usd } from "../../lib/cases";
import { count, percent } from "../../lib/format";
import type { Connection } from "../../lib/live";

const seconds = (s: number | null) =>
  s === null ? "–" : s < 10 ? `${s.toFixed(1)} s` : `${String(Math.round(s))} s`;

/** What the agent cost, how fast it proposed, and how people received its proposals. */
export function CostPanel({ connection }: { connection: Connection }) {
  const metrics = useCaseMetrics(connection);
  if (!metrics.data) return null;
  const m = metrics.data;
  const decided = (m.decisions.approve ?? 0) + (m.decisions.edit ?? 0) + (m.decisions.reject ?? 0);
  return (
    <section className="panel" aria-labelledby="cost-title">
      <div className="panel-head">
        <h2 id="cost-title">Cost and quality</h2>
        <p className="muted">This replay, {m.model_mode} mode</p>
      </div>
      <dl className="tiles">
        <div className="tile">
          <dt>Cost per case</dt>
          <dd className="tile-value">
            {m.cost_per_case_usd === null ? "–" : usd(m.cost_per_case_usd)}
          </dd>
          <dd className="tile-note">
            {count(m.cases_investigated, "case")} investigated, at published prices. The free tier
            bills nothing.
          </dd>
        </div>
        <div className="tile">
          <dt>Time to proposal</dt>
          <dd className="tile-value">{seconds(m.median_seconds_to_proposal)}</dd>
          <dd className="tile-note">
            Median from pick-up to options; 90th percentile {seconds(m.p90_seconds_to_proposal)}.
          </dd>
        </div>
        <div className="tile">
          <dt>Approved as proposed</dt>
          <dd className="tile-value">
            {m.share_approved_unedited === null ? "–" : percent(m.share_approved_unedited)}
          </dd>
          <dd className="tile-note">
            Of {count(decided, "decision")}: {m.decisions.edit ?? 0} edited,{" "}
            {m.decisions.reject ?? 0} rejected.
          </dd>
        </div>
        <div className="tile">
          <dt>Provider calls, last 24 h</dt>
          <dd className="tile-value">
            {m.provider_calls_last_24h} of {m.provider_calls_per_day}
          </dd>
          <dd className="tile-note">
            {count(m.model_calls_replayed, "call")} answered from recordings cost nothing and are
            not counted.
          </dd>
        </div>
      </dl>
    </section>
  );
}
