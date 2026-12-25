import { useLiveDrift } from "../../api/hooks";
import type { ModelReport, Moment } from "../../api/schemas";
import { Icon } from "../../components/Icon";
import { Failure, Loading } from "../../components/States";
import { count, datasetTime, percent } from "../../lib/format";
import type { Connection } from "../../lib/live";

/** The pre-set drift rule applied to the replay now, beside what the study found it worth. */
export function LiveWatch({
  moment,
  connection,
  report,
}: {
  moment: Moment;
  connection: Connection;
  report: ModelReport | undefined;
}) {
  const live = useLiveDrift(moment, connection);
  const alarmedWeeks = report?.drift_weeks.filter((w) => w.alarm.length > 0).length;

  return (
    <section className="panel" aria-labelledby="live-title">
      <div className="panel-head">
        <h2 id="live-title">Live drift watch</h2>
        {live.data?.dataset_time && (
          <p className="muted">On the replay at {datasetTime(live.data.dataset_time)}</p>
        )}
      </div>
      {live.isPending ? (
        <Loading label="Checking the replay" />
      ) : live.isError ? (
        <Failure error={live.error} retry={() => void live.refetch()} />
      ) : (
        <>
          {live.data.alarm.length > 0 ? (
            <p className="verdict is-warning">
              <Icon name="alert" /> The rule alarms: {live.data.alarm.join("; ")}
            </p>
          ) : (
            <p className="verdict is-good">
              <Icon name="check" /> The rule does not alarm now
            </p>
          )}
          <dl className="tiles">
            <div className="tile">
              <dt>Score shift, week over week</dt>
              <dd className="tile-value">
                {live.data.psi_week_over_week === null
                  ? "–"
                  : `PSI ${live.data.psi_week_over_week.toFixed(2)}`}
              </dd>
              <dd className="tile-note">
                {count(live.data.scores_this_week, "score")} this week against{" "}
                {count(live.data.scores_last_week, "score")} the week before. Alarms above{" "}
                {report?.alarm_rule.psi_above ?? 0.2}.
              </dd>
            </div>
            <div className="tile">
              <dt>Observed over predicted</dt>
              <dd className="tile-value">
                {live.data.ratio === null ? "–" : live.data.ratio.toFixed(2)}
              </dd>
              <dd className="tile-note">
                {live.data.observed_late_rate === null || live.data.mean_predicted === null
                  ? "No settled orders yet."
                  : `${percent(live.data.observed_late_rate)} late against ${percent(live.data.mean_predicted)} predicted.`}{" "}
                Calibrated is 1.
              </dd>
            </div>
            <div className="tile">
              <dt>Settled orders</dt>
              <dd className="tile-value">{live.data.matured.toLocaleString("en")}</dd>
              <dd className="tile-note">
                Scored in the last 8 weeks, promised day ended. The ratio counts from{" "}
                {report?.alarm_rule.min_matured ?? 200}.
              </dd>
            </div>
          </dl>
          {report && alarmedWeeks !== undefined && (
            <p className="notice">
              Read the alarm with the study below: on the development months this rule alarmed in{" "}
              {alarmedWeeks} of {report.drift_weeks.length} weeks for this score, so on its own it
              does not tell a drifting model from a steady one. It is shown because it was fixed
              before the data was seen, not because it works.
            </p>
          )}
        </>
      )}
    </section>
  );
}
