import { useModelReport } from "../../api/hooks";
import type { Moment, ModelReport } from "../../api/schemas";
import { Failure, Loading } from "../../components/States";
import { percent } from "../../lib/format";
import type { Connection } from "../../lib/live";
import { href } from "../../lib/route";
import { DriftChart } from "./DriftChart";
import { LiveWatch } from "./LiveWatch";
import { Reliability } from "./Reliability";

const MOMENTS: { moment: Moment; label: string }[] = [
  { moment: "handed_to_carrier", label: "At handover to the carrier" },
  { moment: "ordered", label: "At purchase" },
];

const brier = (v: number) => v.toFixed(3);

function Holdout({ report }: { report: ModelReport }) {
  const { headline } = report;
  return (
    <section className="panel" aria-labelledby="calibration-title">
      <div className="panel-head">
        <h2 id="calibration-title">Calibration on the holdout</h2>
        <p className="muted">
          May to August 2018, scored once · Brier {brier(headline.brier)} · calibration error{" "}
          {percent(headline.calibration_error)}
        </p>
      </div>
      <Reliability
        series={[
          {
            key: "chosen",
            label: `Chosen: ${report.configurations.chosen}`,
            short: "Chosen",
            bins: report.calibration.chosen,
          },
          {
            key: "best_gbm",
            label: "Best gradient-boosted model",
            short: "GBM",
            bins: report.calibration.best_gbm,
          },
        ]}
        caption="Fifteen bins of equal size. Points below the diagonal predicted more lateness than happened."
      />
      <h3>Month by month</h3>
      <div className="table-scroll">
        <table className="data">
          <caption className="visually-hidden">The chosen model on each holdout month</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Orders</th>
              <th scope="col">Late</th>
              <th scope="col">Mean predicted</th>
              <th scope="col">Brier</th>
              <th scope="col">Late found with 50 reviews a day</th>
            </tr>
          </thead>
          <tbody>
            {report.holdout_months.map((m) => (
              <tr key={m.slice}>
                <th scope="row">{m.slice}</th>
                <td>{m.orders.toLocaleString("en")}</td>
                <td>{percent(m.late_rate)}</td>
                <td>{percent(m.mean_p)}</td>
                <td>{brier(m.brier)}</td>
                <td>{percent(m.recall_at_budget)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Study({ report }: { report: ModelReport }) {
  const better = report.drift_months.filter((m) => m.retrained_brier < m.frozen_brier).length;
  return (
    <section className="panel" aria-labelledby="study-title">
      <div className="panel-head">
        <h2 id="study-title">Drift study</h2>
        <p className="muted">Development months only, December 2017 to April 2018</p>
      </div>
      <p>
        A model frozen at the end of November against the same model retrained each month. The rule
        (score PSI above {report.alarm_rule.psi_above}, or observed over predicted outside{" "}
        {report.alarm_rule.ratio_band[0].toFixed(2)} to {report.alarm_rule.ratio_band[1].toFixed(2)}{" "}
        once {report.alarm_rule.min_matured} labels have matured) was fixed before the study ran.
      </p>
      <DriftChart
        weeks={report.drift_weeks}
        caption="Weekly mean predicted risk from the frozen model against the observed late rate."
      />
      <h3>Did retraining help?</h3>
      <p>
        Retraining lowered the Brier score in {better} of {report.drift_months.length - 1} months
        after the first, and raised it in the others. Retraining monthly is not a free win here.
      </p>
      <div className="table-scroll">
        <table className="data">
          <caption className="visually-hidden">Frozen against retrained, by month</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Orders</th>
              <th scope="col">Late</th>
              <th scope="col">Brier, frozen</th>
              <th scope="col">Brier, retrained</th>
            </tr>
          </thead>
          <tbody>
            {report.drift_months.map((m) => (
              <tr key={m.month}>
                <th scope="row">{m.month}</th>
                <td>{m.orders.toLocaleString("en")}</td>
                <td>{percent(m.late_rate)}</td>
                <td>{brier(m.frozen_brier)}</td>
                <td>{brier(m.retrained_brier)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">
        The full write-up is <code>{report.drift_source}</code>; the holdout is{" "}
        <code>{report.holdout_source}</code>, and the model card{" "}
        <code>ml/reports/model-card.md</code>.
      </p>
    </section>
  );
}

export function ModelPage({ moment, connection }: { moment: Moment; connection: Connection }) {
  const report = useModelReport(moment);

  return (
    <main className="model-page" id="main" tabIndex={-1} aria-labelledby="model-title">
      <div className="queue-head">
        <div>
          <h1 id="model-title">Model</h1>
          <p className="lede">
            How the risk scores measured up, and whether they drift. The holdout and the study are
            the committed results; the live watch reads the replay now.
          </p>
        </div>
      </div>

      <nav className="tabs" aria-label="Which score">
        {MOMENTS.map((m) => (
          <a
            key={m.moment}
            className="tab"
            href={href({ view: "model", moment: m.moment })}
            aria-current={m.moment === moment ? "page" : undefined}
          >
            {m.label}
          </a>
        ))}
      </nav>

      <LiveWatch moment={moment} connection={connection} report={report.data} />
      {report.isPending ? (
        <Loading label="Loading the evaluation" />
      ) : report.isError ? (
        <Failure error={report.error} retry={() => void report.refetch()} />
      ) : (
        <>
          <Holdout report={report.data} />
          <Study report={report.data} />
        </>
      )}
    </main>
  );
}
