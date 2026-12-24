import type { QueueItem } from "../../api/schemas";
import { Icon } from "../../components/Icon";
import { label, ordered, value } from "../../lib/factors";
import { percent, promisedDay, warning } from "../../lib/format";

const STAGE: Record<string, string> = {
  ordered: "Awaiting payment approval",
  approved: "Awaiting handover",
  handed_to_carrier: "With the carrier",
};

const SCORED: Record<string, string> = {
  ordered: "early score, at purchase",
  handed_to_carrier: "scored at handover",
};

function Risk({ item }: { item: QueueItem }) {
  if (item.late_by_rule) {
    return (
      <div className="risk">
        <span className="pill is-critical">
          <Icon name="alert" /> Late by rule
        </span>
        <span className="risk-note">Handed over after the promised day</span>
      </div>
    );
  }
  if (item.p_late === null) return <div className="risk muted">Not scored</div>;
  return (
    <div className="risk">
      <span className="risk-value">
        <span className="visually-hidden">Risk of arriving late: </span>
        {percent(item.p_late)}
      </span>
      <span className={`meter${item.moment === "ordered" ? " is-early" : ""}`} aria-hidden="true">
        <span style={{ width: `${Math.max(item.p_late * 100, 1.5)}%` }} />
      </span>
    </div>
  );
}

function Why({ item }: { item: QueueItem }) {
  if (!item.top_factors.length) return <div className="why" />;
  return (
    <ul className="why" aria-label="Largest factors in the score">
      {ordered(item.top_factors).map((f) => {
        const up = f.contribution > 0;
        return (
          <li key={f.feature} className={up ? "raises" : "lowers"}>
            <Icon name={up ? "up" : "down"} />
            <span className="visually-hidden">
              {up ? "Raises the risk: " : "Lowers the risk: "}
            </span>
            <span className="factor-name">{label(f.feature)}</span>{" "}
            <span className="factor-value">{value(f)}</span>
          </li>
        );
      })}
    </ul>
  );
}

export function QueueRow({ item, updated }: { item: QueueItem; updated: boolean }) {
  const stage = STAGE[item.status] ?? item.status.replaceAll("_", " ");
  const scored = item.moment ? SCORED[item.moment] : null;
  return (
    <li className={`queue-row${updated ? " is-updated" : ""}`} data-order={item.order_id}>
      <Risk item={item} />
      <div className="order">
        <p className="order-id" title={item.order_id}>
          <span className="visually-hidden">Order </span>
          {item.order_id.slice(0, 8)}
          {updated && <span className="updated-tag">Updated</span>}
        </p>
        <p className="order-meta">
          {stage}
          {scored && <span className="muted"> · {scored}</span>}
        </p>
        <p className="order-meta muted">{item.category.replaceAll("_", " ")}</p>
      </div>
      <div className="promise">
        <p>
          <span className="muted">Promised </span>
          {promisedDay(item.promised_end)}
        </p>
        {item.promise_passed ? (
          <span className="pill is-serious">
            <Icon name="clock" /> Promise missed
          </span>
        ) : (
          <p className="promise-left">{warning(item.warning_hours)}</p>
        )}
      </div>
      <p className="route">
        <span className="visually-hidden">From </span>
        {item.seller_state}
        <span aria-hidden="true"> → </span>
        <span className="visually-hidden"> to </span>
        {item.customer_state}
      </p>
      <Why item={item} />
    </li>
  );
}
