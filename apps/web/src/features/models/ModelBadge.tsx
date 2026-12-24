import { useModel } from "../../api/hooks";
import type { Moment } from "../../api/schemas";
import { Icon } from "../../components/Icon";
import { percent } from "../../lib/format";

const TITLE: Record<Moment, string> = {
  ordered: "Early scores, at purchase",
  handed_to_carrier: "Scores at handover to the carrier",
};

const points = (d: number) => (d * 100).toFixed(1);

/** The model in service for one moment, and how it did on the holdout, pass or fail. */
export function ModelBadge({ moment, month }: { moment: Moment; month: string | null }) {
  const model = useModel(moment, month);
  const heading = `model-${moment}`;
  return (
    <section className="model" aria-labelledby={heading}>
      <h2 id={heading}>{TITLE[moment]}</h2>
      {model.data ? (
        <>
          <p className="model-version">
            <span className="visually-hidden">Model in service: </span>
            {model.data.version}
          </p>
          {model.data.holdout.passes_protocol_test ? (
            <p className="verdict is-good">
              <Icon name="check" /> Passed its holdout test
            </p>
          ) : (
            <p className="verdict is-warning">
              <Icon name="alert" /> Failed its holdout test
            </p>
          )}
          <p className="model-detail">
            Finds {percent(model.data.holdout.recall_at_budget)} of late deliveries with 50 reviews
            a day. Ranking by time left to the promised date finds{" "}
            {percent(model.data.holdout.lead_time_recall_at_budget)}. Difference{" "}
            {points(model.data.holdout.difference)} points, 95% interval{" "}
            {points(model.data.holdout.difference_low)} to{" "}
            {points(model.data.holdout.difference_high)}.
          </p>
        </>
      ) : (
        <p className="model-detail muted">{model.isError ? "Not available." : "Loading…"}</p>
      )}
    </section>
  );
}
